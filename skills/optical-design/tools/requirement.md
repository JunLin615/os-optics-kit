---
name: requirement
description: The requirements of a workspace used outside an agent host - list them, start one with a name and a statement, choose the current one, edit name and statement; each requirement owns one design tree.
version: 0.1.0
command: os-optics-kit requirement
requires: none
kind: tool
---

# requirement

## When to use

- No host binds your process to a requirement (a plain shell, a script) and the workspace needs one named, or
  holds several: `requirement list`, `requirement new --name NAME`, `requirement use ID`.
- Record what is to be designed: `requirement set --statement TEXT`.

## When not to use

- Inside a host that binds the conversation (`DSH_OSO_DESIGN_ID` is set): `new`, `use` and `set` are refused with
  `REQUIREMENT_HOST_OWNED`; use the host's requirement tool. `list` works everywhere.
- Recording a design: `tools/node.md`. A first `node commit` starts a requirement by itself.

## Inputs

- `list`: every requirement of the workspace and the current one.
- `new --name NAME [--statement TEXT | --statement-file F] [--solution S]`: registers one and makes it current;
  `--solution` also starts its first solution.
- `use ID [--solution S]`: makes it current (default solution: its tree's `HEAD`, else its only one).
- `set [ID] [--name NAME] [--statement TEXT | --statement-file F]`: default the current one; a changed statement
  keeps the earlier one as a dated revision.
- NAME: one line, at most 60 characters. Statement: at most 4000 characters. All take `--workspace DIR` (default:
  the nearest folder upward holding `.os-optics/`).

## Outputs

- `.os-optics/designs/<id>/design.json` (`name`, `requirement`, `revisions`; `title` and `spec` for older
  readers) and `.os-optics/current.json` (`requirement`, `solution`): what `node` commands use by default.
- `list`: `requirements[]` (`id`, `name`, `statement`, `solutions`, `nodes`, `current`), `current`, `history` (nodes
  of the workspace-wide tree of earlier kits).
- Exit 0; 4 refused: `REQUIREMENT_NOT_FOUND` (lists the ids), `REQUIREMENT_HOST_OWNED`, `ARGUMENTS_INVALID`.

## Minimal example

```sh
os-optics-kit requirement new --name "2x beam expander" --statement "780 nm, 3 mm input, shortest length"
os-optics-kit node commit P.json -m "baseline"
os-optics-kit requirement list
```

## Limits

- One current requirement and solution per workspace: parallel workers name theirs
  (`node commit --requirement ID --branch S`).
- Solutions and marks: `tools/node/solutions.md`.

## Version

0.1.0: first version.
