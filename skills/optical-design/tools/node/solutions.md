# node: solutions, marks, status, verify

A requirement owns one tree. A solution is a named line of nodes in it (a solution and its branch are one thing);
it starts from the requirement or from any node. A milestone is a mark on a node. Marks and statuses are appended
beside the tree (`marks.jsonl`); no node or record is rewritten.

## Solutions

```sh
os-optics-kit node solution start asphere --from s1 --title "Custom asphere"
os-optics-kit node solution list
os-optics-kit node solution status s1 abandoned --reason "length floor reached"
os-optics-kit node solution status asphere chosen
os-optics-kit node solution title asphere "Custom asphere, 2 elements"
```

- `start NAME [--from REF|requirement] [--title T]`: registers the solution (default: from the requirement, so its
  first node is a root). Its first `commit --branch NAME` continues `--from`. A taken name gets a suffix: read
  `solution` in the result (`{"solution", "requested", "renamed", "from"}`) and use that name. Outside a host it
  becomes the current solution.
- A `commit --branch NAME` to a name without a record registers it; without `--parent` it forks from `HEAD`'s node.
- `status NAME active|abandoned|chosen [--reason TEXT]`: `abandoned` needs the reason and keeps every node; one
  solution is `chosen` (choosing another makes the earlier one `active`).
- A tree of an earlier kit has no records: its branches read as solutions, and each node as a milestone.

## Marks

```sh
os-optics-kit node mark asphere delivery -m "delivered"
os-optics-kit node unmark 3f9a2c milestone
```

- `milestone`: worth a person's attention (a baseline, an accepted change); `delivery`: what was delivered.
- A node somebody committed is a milestone (`commit --no-mark`: not). A node the Kit committed for a finished run
  is not, until marked. People see the milestones; the other nodes fold away.

## Status

`node status [--solution NAME]`: one bounded JSON document, however large the tree: `requirement` (`id`, `name`,
`statement`), `solutions[]` (`name`, `title`, `status`, `reason`, `from`, `head`, `nodes`, `milestone_count`,
`milestones[]` newest 20 with `label` and `message`, `last`, `metrics`, `conversations`, `running`), `chosen`,
`counts`, `unassigned`. `metrics.items[]`: each target at the newest node with metrics; `best` only where the
stored metric states a bound (`better`: `lower`, `higher` or `margin`). Read this instead of walking `node log`.

## Verify

`node verify [REF] [--solution NAME] [--no-engine] [--all-nodes]`: a node, a solution or the whole tree: every
Project and artifact against its hash, the metrics against their evidence, every parent, branch and `HEAD`, every
solution record and mark. `ok` false and exit 1 when something is wrong; `nodes[]` lists the nodes with a problem,
`refs`, `solutions` and `marks` their `problems[]` (`HEAD_DANGLING`, `SOLUTION_FROM_MISSING`,
`MARK_NODE_MISSING`, ...).
