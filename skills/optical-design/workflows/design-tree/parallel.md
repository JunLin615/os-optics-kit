# design-tree: several workers, inside a host and outside

## One writer per solution

- Several workers may work on one requirement at once. Each writes its own solution; never commit to a
  solution another worker writes.
- Two workers that ask for one name both succeed: the second gets `NAME-2` (`"renamed":true` from
  `solution start`, `renamed_from` from a first commit). Always use the name in the answer.
- `REF_CHANGED` on a commit: someone else wrote that solution. Read `node status`, continue on your own.
- Reading never blocks a writer: `node status`, `show`, `diff`, `verify`.

## Inside a host that binds conversations (the OS Optics app)

The host binds each conversation to one requirement and one solution. Its `requirement` tool changes that:
actions `current`, `list`, `show` (read), `new`, `continue`, `solution`, `derive`, `rename`.

- `node` commands need no `--requirement`, and a commit without `--branch` writes your solution. `HEAD` and the
  default of `node log` mean your solution's own line.
- A conversation that has no requirement yet, in a workspace that already has some: writes are refused
  (`REQUIREMENT_CHOICE`) until its lead chooses with `continue` or `new` (a short name and the full statement).
  Reads are never refused: `list`, `show`, `node status --requirement ID`. Choose from the user's words and
  the record; taking up an existing requirement is normal. Unclear: in `user-directed` mode ask the user and end
  the turn; in `autonomous` mode continue the one the user means, else start a new one.
- A helper cannot choose or rename. Refused the same way, it tells its lead and stops writing until the lead
  has chosen.
- `continue` on a requirement another conversation is working on gives you a solution of your own, started
  from that solution's newest node. Read the name in the answer.
- An alternative, or a helper's own line: `solution` (`from`: `current`, `requirement` or a node id), called by
  the worker that will write it. `node solution start` does not move you there: a commit to another solution
  that has nodes is refused (`VARIANT_BASELINE_PROTECTED`).
- A solution name the kit refuses (`BRANCH_NAME_INVALID`) is refused by the tool too.
- The user raises something else to design: `new` or `continue` first, then work.
- `os-optics-kit requirement new|use|set` answer `REQUIREMENT_HOST_OWNED`; `requirement list` works.

## Outside a host (a plain shell, a script)

- The workspace keeps one current requirement and solution; `node` commands use them
  (`tools/requirement.md`).
- In an empty workspace the first `node commit` starts a requirement and its solution `s1` and says so
  (`requirement_created`). Name it: `requirement set --name NAME --statement TEXT`.
- For a helper: `node solution start NAME --from REF`, give it the name the answer returns. Workers share the
  one current solution, so each names its own: `node commit P.json --requirement ID --branch NAME`.
- A workspace an earlier kit wrote keeps its workspace-wide tree: commands go on using it, its `main` and other
  branches read as solutions, each node as a milestone, and nothing is moved. `requirement new` starts a
  requirement beside it; `--requirement none` names the old tree afterwards.
