---
name: optical-review
description: An independent optical review by temporary staff: the routes, the design tree and the physics behind them judged from a fresh context, in two stages, with optional methods and experiments proposed rather than run.
version: 0.3.0
command: os-optics-kit team review
requires: none
kind: workflow
---

# optical-review

## When to use

- The lead wants a second optical mind: progress has stalled, a new structure is on the table, a route is about to
  be stopped, or the design is about to be delivered.
- You are the reviewer and were given a review brief.

## When not to use

- Checking whether the team still solves the user's problem: `workflows/mission-review.md`.
- Running optimisation or studies: that is a commander's mandate (`workflows/design-team.md`).

## Inputs

**Lead.** `team review start optical [--focus TEXT]`; start a helper with a fresh context and give it only the
returned `prompt` (`workflows/design-team/hosts.md`). When final.md arrives, decide; requested experiments
become tasks or are declined, with your reason in the ledger.

A review covers the design, results and criteria it started from, so it is worth most once the studies behind the
claim have finished and the criteria are recorded. A criterion revised later needs its own review, or is reported as
unreviewed. Questions go in `--focus`; a draft report beside the prompt would steer the first judgement.

**Reviewer, stage one.** Your brief has the user's requirement, the routes with their intent, each solution's newest
node with its metrics and the facts on record; it leaves out the team's views and strategies. Read raw material as you need it
(`node show REF`, `summary RUN`, `edit P.json --describe`) and judge: the physical limits of the problem, each
route and its design intent, new starting points or structures, experiments that would settle open questions.
Submit: `team review submit ID FILE --stage initial`.

**Reviewer, stage two.** `team review history ID` writes the team's records (criteria versions, strategies, views,
route notes, earlier reviews). Compare them with your judgement: where do they differ, and which is better founded?
Submit `--stage final`.

**Methods are optional.** Per-surface diagnosis, fair evaluation of new structures, structure mutation, grafting
and parameter-space mapping: `workflows/optical-review/methods.md`. Use one only when it helps you understand.

## Outputs

- `.os-optics/team/reviews/RN/initial.md` and final.md: the judgement, separating what evidence shows from what
  you infer, with node ids for every number, and what would change your mind.
- For the delivery, a line per review: `basis` node, question, conclusion, later changes it did not see (`team status`,
  `tools/team/record.md`). "R2 on s1·7, is the wavefront balanced over the field? Yes to 0.7 field, edge open. The later
  L3 spacing and yield goal were not reviewed."

## Minimal example

```sh
os-optics-kit team review start optical --focus "is the cemented doublet route worth more effort?"
# reviewer:
os-optics-kit team review submit R3 initial.md --stage initial
os-optics-kit team review history R3
os-optics-kit team review submit R3 final.md --stage final
```

## Limits

- Staff do not edit Projects, optimise or rerun what exists; experiments are requests to the lead.
- A review advises; the lead decides and keeps earlier criteria on record. Extra work it proposes is weighed by the
  question it settles for the user; the rest is offered (`workflows/delivery-depth.md`).

## Version

0.3.0: when to start one, what it covers.
