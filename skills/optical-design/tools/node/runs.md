# node: nodes from finished runs

Every finished run is recorded. You do not commit to keep a result; you commit or mark to say that a result
matters.

## What happens

- A finished run with a current result becomes a node of the current solution. Its parent is the solution's
  newest node and its evidence is archived. It is not a milestone.
- The run's output names the node in one line:
  `{"node":{"node_id":"5a1e...","label":"s1·4","solution":"s1","requirement":"d-66dc...","created":true}}`.
  `os-optics project run` prints it on stderr (its stdout stays the result); `os-optics-kit live run` prints it
  on stdout.
- `created` false: the solution's newest node already records this state, so a repeated run adds nothing.
- A finished study (sweep, sensitivity, tolerance, zoom, optimize) is one node: the study's Project with its
  result summary attached. Its samples are never nodes.

## When there is no node

- The run failed, was cancelled, or its result is stale: fix and run again.
- No `{"node":...}` line at all: the workspace has no requirement yet, or this `os-optics` is the plain Engine
  without the kit's feed. `node commit P.json --run RUN -m MSG` records the run, and starts the requirement when
  there is none.
- A `{"warning":...}` line in place of the node line: recording failed, the run did not. Commit it yourself.

## What to do with the node

- Cite it: its `label` or 12 hex of its `node_id`.
- It matters to a person (a baseline, an accepted change): `node mark REF milestone -m "why"`, or
  `node commit P.json --run RUN -m "why"`, which reuses the same node (`adopted` true) and attaches your message.
- It was a dead end: nothing to do. Nodes that are not milestones stay folded away for people and remain
  available to you (`node status`, `node show REF`).
