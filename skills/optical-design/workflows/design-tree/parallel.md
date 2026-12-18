# design-tree: several workers, inside a host and outside

## One writer per solution

- Several workers may work on one requirement at once. Each writes its own solution; never commit to a
  solution another worker writes.
- For a helper: `node solution start NAME --from REF`, give it the name the answer returns; it runs and
  commits with `--branch` set to that name.
- Two workers that ask for one name both succeed: the second gets `NAME-2` (`"renamed":true` from
  `solution start`, `renamed_from` from a first commit). Always use the name in the answer.
- `REF_CHANGED` on a commit: someone else wrote that solution. Read `node status`, continue on your own.
- Reading never blocks a writer: `node status`, `show`, `diff`, `verify`.

## Inside a host that binds conversations (the OS Optics app)

- The host binds each conversation to one requirement and one solution: `node` commands need no
  `--requirement`, and a commit without `--branch` writes the bound solution. A commit to another solution
  that already has nodes is refused (`VARIANT_BASELINE_PROTECTED`).
- Starting, continuing or renaming a requirement and starting a solution go through the host's
  `requirement` tool (actions `new`, `continue`, `solution`, `rename`). `os-optics-kit requirement new|use|set`
  answer `REQUIREMENT_HOST_OWNED` there; `requirement list` works.
- A new conversation in a workspace that already has requirements chooses before its first write: continue
  one, or start a new one. Continue when the user's request is clearly one of them; ask the user when it is
  unclear (unattended: decide and record why). Give a new requirement a short name and the full statement.
- The user raises something else to design: switch requirement first, then work.

## Outside a host (a plain shell, a script)

- The workspace keeps one current requirement and solution; `node` commands use them
  (`tools/requirement.md`).
- In an empty workspace the first `node commit` starts a requirement and its solution `s1` and says so
  (`requirement_created`). Name it: `requirement set --name NAME --statement TEXT`.
- A workspace an earlier kit wrote keeps its workspace-wide tree: commands go on using it, its `main` and other
  branches read as solutions, each node as a milestone, and nothing is moved. `requirement new` starts a
  requirement beside it; `--requirement none` names the old tree afterwards.
- Parallel workers share the one current solution, so each names its own:
  `node commit P.json --requirement ID --branch NAME`.
