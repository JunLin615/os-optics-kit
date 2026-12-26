# node: solutions, milestones, status

A requirement owns one tree. A solution is a named line of nodes in it, starting from the requirement or from
any node. A milestone is a mark on a node. Statuses and marks are added beside the tree; no node is rewritten.

## Solutions

```sh
os-optics-kit node solution start asphere --from s1 --title "Custom asphere"
os-optics-kit node solution list
os-optics-kit node solution status s1 abandoned --reason "length floor reached"
os-optics-kit node solution status asphere chosen
os-optics-kit node solution title asphere "Custom asphere, 2 elements"
```

- `start NAME [--from REF|requirement] [--title T]` answers
  `{"solution":"asphere","requested":"asphere","renamed":false,"from":{"node":"..."}}`. A taken name gets a
  suffix (`asphere-2`, `renamed` true): use the name in `solution`. Default `--from`: the requirement, so the
  solution starts with no parent. Outside a host it becomes the current solution.
- Bound by a host, start a solution with the host's `requirement` tool (action `solution`) instead:
  `solution start` there leaves your commits on the bound solution (`current` false; `next` says what to do;
  `workflows/design-tree/parallel.md`).
- The solution has no node until its first `commit --branch NAME`, which continues from `--from`; until then
  no REF.
- A `commit --branch NAME` to a name never started also starts that solution, from the current node.
- `status NAME active|abandoned|chosen [--reason TEXT]`: `abandoned` needs the reason, keeps every node. One
  solution is `chosen`: choosing another makes the earlier `active`.

## Milestones and the delivery

```sh
os-optics-kit node mark asphere delivery -m "delivered"
os-optics-kit node mark 3f9a2c milestone -m "meets the spot target"
os-optics-kit node unmark 3f9a2c milestone
```

- `milestone`: worth a person's attention (a baseline, an accepted change). `delivery`: what was handed over.
- A node from `node commit` is a milestone (`--no-mark`: it is not). A node a finished run recorded by itself
  (`tools/node/runs.md`) is not one until you mark it.
- Answer: `{"node_id","label","mark","on","marks":["milestone","delivery"]}`.
- `delivery` also answers `criteria_changes`, against the first evaluation in the requirement: `targets[]` with
  `change` (`changed`: `changes` before and after; `absent`: the original `criterion`), `nodes` (where; `message` null:
  no reason recorded) and `original_result`; `conditions` (aperture, sources); `planes` (moved); `studies`
  (tolerance yield goal, compensation, method).

## Status

`node status [--solution NAME]`: one document of bounded size, however large the tree.

- `requirement`: `id`, `name`, `statement`. `current`: the solution your commits go to. `chosen`.
- `solutions[]`: `name`, `title`, `status`, `reason`, `from` (`node`, `solution`), `head`, `nodes`,
  `milestone_count`, `milestones[]` (the newest 20: `node_id`, `label`, `message`, `marks`), `last` (the newest
  node), `metrics`.
- `solutions[].running`: the runs not finished yet, newest first, at most 20: `case`, `attempt`, `started_at`,
  and when known `conversation` and `activity`. Wait for them, or work on another solution.
- `metrics.items[]`: each target at the solution's newest node with metrics: `id`, `value`, `unit`, `status`.
  `best` (a node and its value) appears only where the target has a bound (`better`: `lower`, `higher` or
  `margin`).
- `counts`, `unassigned` (nodes of no solution), `truncated`. `metrics_skipped` true: ask with `--solution NAME`. `off_line`: a node left off the line by `node ref`; never `last`.
