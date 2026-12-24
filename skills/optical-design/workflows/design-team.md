---
name: design-team
description: Lead a long optical design with a team, independent reviews, continued exploration and private learning.
version: 0.6.0
command: os-optics-kit team
requires: none
kind: workflow
---

# design-team

Apply `farema.effective` from `os-optics-kit mode` when present. Skip this protocol for `off` (solo) or
`conventional_ma` (ordinary helpers). Never restore disabled components.

## When to use

- A design of many runs, several routes or sessions, or a hard goal.
- Resuming one: `team status` and `team brief lead` rebuild the picture.

## When not to use

- A short task (one case, edit or study): work directly with `workflows/design-tree.md`.
- Design mode `user-directed` (`tools/mode.md`), unless the user asks or began it.

## Inputs

**You are the lead.** Keep the user's root goal: `team init --brief FILE` with their words verbatim; record later
changes as `ledger add user-change TEXT --source WHERE`. Your criteria, assumptions and strategies are yours to
revise (`ledger add criterion ... --supersedes ID`), the strategy entry too when the depth changes; the user's
words are never rewritten.

**Plan routes** (`team route open`) and when to pause them. Give each a solution (`node solution start NAME`). While a requirement of the user
is unmet and they have not stopped or redirected the task, keep trying new starts and structures; vary the
effort. Your own criteria do not hold up delivery (`workflows/delivery-depth.md`). A stopped route is not an
infeasible one.

**Delegate by mandate.** `team task open NAME --mandate TEXT` (goal, the question it settles, limits, authority), then
`team brief tactical-commander --task NAME` and start a fresh helper with only the `prompt`. The commander chooses its
methods and helpers and leaves `team task handoff` notes. Wait for its completion message rather than polling.
A task or route whose question your evidence has settled can close.

Read `node status` and raw results; `team status` lists changes.

**Seek independent judgement** when useful.
`team review start optical` (`workflows/optical-review.md`) or `team review start mission`
(`workflows/mission-review.md`). Give a fresh helper only the `prompt`; read its final.md; you decide.
Decide again as the work grows; a review covers what existed when it started.

**A secretary** (`team brief secretary`) keeps records, handoffs and helper succession in order; it decides no strategy.

**Record honestly.** Facts need evidence; interpretations are views; mark metrics `--layer final|proxy|diagnostic`.
Lessons worth keeping: `guides/knowledge.md`.

Helpers per host: `workflows/design-team/hosts.md`. In autonomous mode nobody answers questions
(`tools/mode.md`): decide, record assumptions, never wait.

## Outputs

- `.os-optics/team/` by the design tree: requirement, ledger, routes, tasks, reviews, briefs, skills.
- A delivered design whose report cites node ids, keeps facts, views and open questions apart, and names each
  review's basis node and what changed since.

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team task open gal-opt --mandate "drive galilean to the WFE goal"
os-optics-kit team brief tactical-commander --task gal-opt
os-optics-kit team review start optical --focus "is galilean worth more effort?"
```

## Limits

- No quotas: how often to review, explore or delegate is your call.
- Isolation and permissions come from the host. Only a fresh helper's review, never yours, is independent
  (`tools/team/record.md`).

## Version

0.6.0: review coverage. 0.1.0: first version.
