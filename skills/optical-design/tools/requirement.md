---
name: requirement
description: The requirements of a workspace used outside an agent host - list them, start one with a name and a statement, choose the current one, edit its name and statement; each requirement owns one design tree.
version: 0.2.0
command: os-optics-kit requirement
requires: none
kind: tool
---

# requirement

A requirement is what is to be designed. It owns one design tree; its solutions and nodes are in
`tools/node.md`.

## When to use

- Which requirements does this workspace hold, and which is current: `requirement list` (works everywhere).
- No host binds your process (a plain shell, a script) and you want to name the requirement, record its
  statement, start a second one or switch: `requirement new`, `set`, `use`.

## When not to use

- Inside a host that binds the conversation to a requirement: `new`, `use` and `set` answer
  `REQUIREMENT_HOST_OWNED`. Use the host's requirement tool (`workflows/design-tree/parallel.md`).
- Just to record a design: the first `node commit` of an empty workspace starts a requirement by itself.

## Inputs

- `list`.
- `new --name NAME [--statement TEXT | --statement-file F] [--by WHO] [--solution S]`: starts a requirement and makes it
  current. `--solution` also starts its first solution; without it the first commit starts `s1`.
- `use ID [--solution S]`: makes it current. Default solution: the one last worked on, else its only one.
- `set [ID] [--name NAME] [--statement TEXT | --statement-file F] [--by WHO]`: default the current one. A new
  statement keeps the earlier one as a dated revision (the newest 20) and the first one always.
- `--by user` when the statement is the user's own words, else `assistant` (default). It is recorded with the change.
- NAME: one line, at most 60 characters. Statement: what is to be designed, in full, at most 4000 characters.
- All take `--workspace DIR` (default: the nearest folder upward that holds `.os-optics/`).

## Outputs

- `list`: `{"requirements":[{"id","name","statement","solutions","nodes","current"}],"current":{"requirement",
  "solution","bound"},"history"}`. `bound` true: a host chose it. `history`: the nodes of the workspace-wide
  tree an earlier kit wrote, if any (`node ... --requirement none` reads it).
- `new`, `use`, `set`: `{"requirement":{"id","name","statement"},"solution","current"}`.
- Files: `.os-optics/designs/<id>/design.json` (`revisions` and `original` with `by` where known) and
  `.os-optics/current.json` (what `node` commands use).
- Exit 0; 4 refused: `REQUIREMENT_NOT_FOUND` (the error lists the ids), `REQUIREMENT_HOST_OWNED`,
  `ARGUMENTS_INVALID`. Next steps: `workflows/design-tree/refusals.md`.

## Minimal example

```sh
os-optics-kit requirement new --name "2x beam expander" --statement "780 nm, 3 mm input, shortest length"
os-optics-kit node commit P.json -m "baseline"
os-optics-kit requirement list
os-optics-kit requirement use d-66dcbdce1ad4 --solution s1
```

## Limits

- One current requirement and solution per workspace: parallel workers name theirs
  (`node commit --requirement ID --branch S`).
- A requirement that has no node yet has no tree: `node status` answers `TREE_NOT_FOUND` until the first commit.

## Version

0.2.0: `--by`, `original`. 0.1.0: first version.
