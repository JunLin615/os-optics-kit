---
name: design-tree
description: Work on a requirement through its design tree - read its state first, finished runs become nodes, mark milestones, start a solution before an alternative, close solutions, deliver when the request is supported.
version: 0.3.0
command: os-optics-kit node
requires: os-optics>=0.18,<0.19
kind: workflow
---

# design-tree

A **requirement** is what is to be designed; it owns one tree. A **solution** is a named line of nodes
answering it. A **node** is one recorded design with metrics and evidence; a **milestone** is a node marked for
people.

## When to use

- Any design work of more than one run.

## When not to use

- Samples of a sweep or study: the study is one node (`tools/study.md`).
- Options: `tools/node.md`. Refusals and what to do: `workflows/design-tree/refusals.md`.

## Inputs

In order:

1. **Read the state.** `os-optics-kit node status`: one document: the `requirement`, each
   solution's `status`, newest node (`last`), `milestones`, `metrics`, the `current` solution. Read it
   first, not `node log`. `TREE_NOT_FOUND`: nothing is recorded yet, go to step 2 (if it lists `requirements`,
   choose one: `tools/requirement.md`).
2. **Run.** `os-optics project run P.json --out-dir RUN`. A finished run with a current result becomes a node
   of the current solution; stderr names it:
   `{"node":{"label":"s1·4",...}}`. A failed or stopped run makes
   none. No such line: nothing was recorded (`tools/node/runs.md`), so commit (step 3).
3. **Mark a milestone**: the baseline, an accepted change, an optimization or tolerance result. Write figures
   first, then `node commit P.json --run RUN --artifact ROLE=FILE -m "what changed, why"`. It answers
   `node_id`, `label`, `"milestone":true` and reuses the run's node while it is the newest. In `-m`,
   call your own thresholds, rankings and shortlists `assumed`; a target added only to steer a search gets an id
   starting `assumed_` and stays out of the delivered Project.
4. **Try an alternative**: start a solution first. Bound by a host: its `requirement` tool, action `solution`.
   Else `node solution start NAME --from REF --title TEXT`; read `solution` in the answer (a taken name comes
   back as `NAME-2`) and commit with `--branch` set to it. More: `workflows/design-tree/parallel.md`.
5. **Compare, go back.** `node diff A B --metrics-only`; `node checkout REF --out P.json`, edit, run.
6. **Close a solution.** `node solution status NAME abandoned --reason TEXT` (its nodes stay), or `chosen`.
7. **Check.** `node verify` (`ok` false: the record is damaged); `node reproduce REF` reruns a node and
   compares: `tools/node/check.md`.
8. **Deliver** once the requested outcome is supported (`workflows/delivery-depth.md`):
   `node mark REF delivery -m TEXT`. Cite the `label` or 12 hex of the `node_id` by each metric you quote.

Long computing: `node layout floating` before, `docked` after.

## Outputs

- `.os-optics/designs/<id>/`: the requirement's tree, solutions and marks.

## Minimal example

```sh
os-optics-kit node status
os-optics project run P.json --out-dir run
os-optics-kit node commit P.json -m "baseline" --run run
os-optics-kit node solution start asphere --from s1
os-optics-kit node commit Q.json --branch asphere -m "12 mm aperture" --run run-q
os-optics-kit node solution status s1 abandoned --reason "too long"
os-optics-kit node mark asphere delivery
```

## Limits

- A node keeps its run's metrics; `reproduce` recomputes them.

## Version

0.3.0: delivery depth. 0.2.0: requirements, solutions, run nodes, verify, reproduce. 0.1.0: first version.
