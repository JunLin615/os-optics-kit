# node: nodes from finished runs

Every finished run is recorded. You do not commit to keep a result; you commit or mark to say that a result
matters.

## What is recorded

- A run that finishes with a result, targets met or not, becomes a node of its solution. Its parent is the
  solution's newest node and its evidence is archived. It is not a milestone.
- Which runs: `os-optics project run` and `edit --run` in the OS Optics app, and `os-optics-kit live run`
  anywhere. A plain `os-optics project run` in your own shell is not recorded: commit it.
- Which requirement: the one the host bound you to, for runs of a Project in its workspace written in your
  working folder (a library case is no node, whatever its `--out`). Outside a host: the current requirement of
  the workspace that holds the Project file, wherever the command is started.
- The run names its node in one line on stderr, after its own output. Stdout is unchanged.
  `{"node":{"node_id":"5a1e...","label":"s1·4","solution":"s1","requirement":"d-66dc...","created":true}}`
- `created` false: the solution's newest node already records this state, so the repeated run added nothing.
- `edit --run` prints no such line: its node is `last` of your solution in `node status`.
- A finished study (`sweep`, `sensitivity`, `tolerance`, `zoom`, `optimize`, `study run`) is one node: its
  Project with the result summary attached (role `study.result`). The command's stdout document names it as
  `node`. The node has no metrics of its own, and the samples are never nodes.

## When there is no node line

| You see | It means | Do next |
| --- | --- | --- |
| the run failed or was cancelled, or `LIVE_INPUT_CHANGED` | there is no result to record | fix it, run again |
| a good run, no line | no requirement yet, a workspace with only an earlier kit's tree, the plain Engine, or a Project with configurations (zoom) | `node commit P.json --run RUN -m MSG`: it starts the requirement when there is none. With configurations: commit without `--run` |
| `{"warning":{"code":"NODE_NOT_RECORDED","message","reason"}}` on stderr (`live run`, a study) | recording failed, the run did not | once, the command at the end of `message`, as it is (`node commit <Project> --run <run> ... --no-mark`; a study: `--artifact study.result=<summary>`; reason `BASE_PROJECT_NOT_FOUND`: put the base Project's path for `PROJECT.json`); if that is refused, follow its `code` |

The app's `os-optics` prints no warning: there a missing line is the only sign.

## What to do with the node

- Cite it: its `label` or 12 hex of its `node_id`. In a command give the `node_id` (6 or more hex; `node log
  SOLUTION` lists it beside each label) or `SOLUTION~N` (N back from the newest): a label is not a REF.
- It matters to a person (a baseline, an accepted change): `node mark REF milestone -m "why"`.
  `node commit P.json --run RUN -m "why"` does the same and reuses the node while it is the solution's newest
  (`adopted` true); after later nodes it makes a new one.
- It was a dead end: nothing to do. Nodes that are not milestones stay folded away for people and remain
  available to you (`node status`, `node show REF`).
