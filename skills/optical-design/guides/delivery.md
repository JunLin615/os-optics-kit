---
name: delivery
description: Maintain a separate set of complete native designs on one requirement and replay membership, role decisions and measured spend. Use paired assembly measurements to check one physical focus across all fields.
version: 0.1.0
command: os-optics-kit node portfolio
requires: os-optics>=0.19,<0.20
kind: guide
---

# Delivery portfolios

## When to use

- Someone needs an editable set of alternatives, optionally with a fixed capacity or CPU budget, and an
  ordered history of every selection. A solo designer can use it without team tools.
- Use `guides/delivery/imaging.md` for common-plane evidence and nested focus comparisons.

## When not to use

- For physical receivers, mounts and breadboards use `guides/optomechanical-assembly.md`.
- An ordinary milestone or one successful design can use the marks in `tools/node/solutions.md`.
- Use `tools/study/budget.md` for the worker-equivalent ledger of a standalone study.

## Inputs

- Work on one requirement. Commit a complete Project and resources using `tools/node.md`.
- `init REF` is enough. Add `--capacity`, `--budget-us` or `--host` only when needed. A host needs a budget.
  The seed occupies one removable slot.
- Read `list` before an edit. Pass the observed revision as `--expect`. Under a budget also pass cumulative
  optical CPU in microseconds as `--spent-us`; leave it out when a host meters. Use `add REF`, `replace KEY REF`, `remove KEY` or `restore KEY`.
  A full portfolio still accepts an atomic replacement. Re-read after a competing change.
- Only the sole designer or lead can edit or `close`. Close only when authorized work has ended.
  `event --help` lists role, review and receipt operations. An explicit meter supplies execution counters.

## Outputs

- `list` gives active keys, historical keys, revision, role assignments and balance inputs.
- `snapshot --cuts 25 50 75 100` includes issue at zero. Unknown cuts have null membership.
  An open cut stays unknown until the reading passes it. Without a budget there are no percentage cuts and
  `export` works at any time.
- After closing a budgeted portfolio use `export --out DIR --projects`. Keep the ledger and membership with the analyst.
  Give the evaluator only cleared anonymous Projects and notices. Save the terminal head separately.
  `replay DIR/ledger.json --head HASH` verifies the chain. `study budget --delivery DIR/ledger.json`
  accounts for attempts without charging their workers twice.

## Minimal example

Run in a new workspace from the source checkout.

```sh
os-optics-kit node commit cases/achromatic-imaging/project.json --workspace run-choices
os-optics-kit node portfolio init HEAD --workspace run-choices
os-optics-kit node portfolio list --workspace run-choices
```

## Limits

- A manual CPU entry lacks host verification. The caller must enforce workspace isolation and execution limits.
- Never put credentials or private reasoning in public evidence. Issue-time inputs remain frozen.

## Version

0.1.0 introduces the opt-in portfolio and assembly workflow.
