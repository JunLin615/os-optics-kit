---
name: design-team
description: Run a long or open-ended optical design as a resident lead with temporary staff, commanders and secretaries: the root goal kept verbatim, delegation by mandate, independent optical and mission reviews, honest records, continued exploration and private learning.
version: 0.4.0
command: os-optics-kit team
requires: none
kind: workflow
---

# design-team

## When to use

- A design of many runs, several routes or sessions, or a hard goal.
- Resuming one: `team status` and `team brief lead` rebuild the picture.

## When not to use

- A short task (one case, one edit, one study): work directly with `workflows/design-tree.md`.
- Design mode `user-directed` (`tools/mode.md`), unless the user asks or began it.

## Inputs

**You are the lead.** Keep the user's root goal: `team init --brief FILE` with their words verbatim; record later
changes as `ledger add user-change TEXT --source WHERE`. Your criteria, assumptions and strategies are yours to
revise (`ledger add criterion ... --supersedes ID`); the user's words are never rewritten.

**Strategy is intelligence.** Decide the routes (`team route open`), why each exists, and when to pause or stop
investing. Each route works on its own solution (`node solution start NAME`). While the goal is unmet and the
user has not stopped or redirected the task, keep trying new starts and structures; vary the effort, never
stop. A stopped route is not an infeasible one. Depth and when to deliver:
`workflows/delivery-depth.md`.

**Delegate by mandate.** For a block of execution, `team task open NAME --mandate TEXT` (goal, limits, authority),
then `team brief tactical-commander --task NAME` and start a fresh helper with only the returned `prompt`. The
commander chooses its own methods and helpers; do not script its steps. It leaves `team task handoff` notes.

**Keep your own eyes.** Read `node status` and raw results (`node show`, runs); `team status` lists changes.

**Ask for independent judgement** at moments you judge useful (a plateau, a new route, before delivery):
`team review start optical` (`workflows/optical-review.md`) or `team review start mission`
(`workflows/mission-review.md`). Give a fresh helper only the `prompt`; read its final.md; you decide.
Decide again as the work grows.

**A secretary** (`team brief secretary`) keeps records, handoffs and helper succession in order; it decides no
strategy.

**Record honestly.** Facts need evidence; interpretations are views; mark metrics `--layer final|proxy|diagnostic`.
Lessons worth keeping: `guides/knowledge.md`.

Helpers per host: `workflows/design-team/hosts.md`. In autonomous mode nobody answers questions
(`tools/mode.md`): decide, record assumptions, never wait.

## Outputs

- `.os-optics/team/` by the design tree: requirement, ledger, routes, tasks, reviews, briefs, skills.
- A delivered design whose report cites node ids and keeps facts, views and open questions apart.

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team task open gal-opt --mandate "drive galilean to the WFE goal"
os-optics-kit team brief tactical-commander --task gal-opt
os-optics-kit team review start optical --focus "is galilean worth more effort?"
```

## Limits

- No quotas or fixed cadence: how often to review, explore or delegate is the lead's call.
- Isolation and permissions come from the host. Only a fresh helper's review, never yours, is independent
  (`tools/team/record.md`).

## Version

0.4.0: delivery depth. 0.3.0: solutions. 0.2.0: decide again; independent review. 0.1.0: first version.
