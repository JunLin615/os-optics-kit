---
name: design-team
description: Run a long or open-ended optical design as a resident lead with temporary staff, commanders and secretaries: the root goal kept verbatim, delegation by mandate, independent optical and mission reviews, honest records, endless exploration and private learning, on any agent host.
version: 0.1.0
command: os-optics-kit team
requires: none
kind: workflow
---

# design-team

## When to use

- The design will take many runs, several routes or more than one session, or the goal is hard to reach.
- Resuming such a design: `os-optics-kit team status` and `team brief lead` rebuild the picture.

## When not to use

- A short task (one case, one edit, one study): work directly and record milestones (`workflows/design-tree.md`).
  Use as much of this page as the task needs and no more.
- Design mode `user-directed` (`tools/mode.md`), unless the user asks or began it.

## Inputs

**You are the lead.** Keep the user's root goal: `team init --brief FILE` with their words verbatim; record later
changes as `ledger add user-change TEXT --source WHERE`. Your criteria, assumptions and strategies are yours to
revise (`ledger add criterion ... --supersedes ID`); the user's words are never rewritten.

**Strategy is intelligence.** Decide the routes (`team route open`), why each exists, and when to pause or stop
investing. While the goal is unmet, keep trying new starting points and structures; vary the effort, never stop.
A stopped route is not an infeasible one.

**Delegate by mandate.** For a block of execution, `team task open NAME --mandate TEXT` (goal, limits, authority),
then `team brief tactical-commander --task NAME` and start a fresh helper with only the returned `prompt`. The
commander chooses its own methods and helpers; do not script its steps. It leaves `team task handoff` notes.

**Keep your own eyes.** Read raw results yourself (`node log`, `node show`, runs) whenever you choose, not only
reports. `team status` lists what changed; you decide what it means.

**Ask for independent judgement** at moments you judge useful (a plateau, a new route, before delivery):
`team review start optical` (`workflows/optical-review.md`) or `team review start mission`
(`workflows/mission-review.md`). Give the reviewer only the `prompt`; read its final.md; you decide.

**A secretary** (`team brief secretary`) can keep records, handoffs and helper succession in order when they grow;
it organises and may consult staff, but changes no strategy or authority.

**Record honestly.** Facts need evidence; interpretations are views; mark metrics `--layer final|proxy|diagnostic`.
Lessons worth keeping: `guides/knowledge.md`.

How helpers, isolation and permissions map onto your host: `workflows/design-team/hosts.md`.

## Outputs

- `.os-optics/team/` beside the design tree: the requirement, ledger, routes, tasks, reviews, briefs, skills.
- A delivered design whose report cites node ids and separates facts, views and open questions.

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team route open galilean --intent "negative first group, shortest length"
os-optics-kit team task open gal-opt --mandate "drive galilean to the WFE goal; stop if it plateaus"
os-optics-kit team brief tactical-commander --task gal-opt
os-optics-kit team review start optical --focus "is galilean worth more effort?"
os-optics-kit team status
```

## Limits

- No quotas or fixed cadence: how often to review, explore or delegate is the lead's judgement.
- Isolation and permissions come from the host.

## Version

0.1.0: first version.
