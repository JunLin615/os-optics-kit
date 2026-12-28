---
name: design-team
description: Lead a long optical design with a team, independent reviews, continued exploration and private learning.
version: 0.6.0
command: os-optics-kit team
requires: none
kind: workflow
---

# design-team

Follow `farema.effective` in `os-optics-kit mode`. Skip for `off` or `conventional_ma`. Respect disabled components.

## When to use

- Hard, multi-route or long designs, including short tasks growing into repeated optimisation.
- Resume with `team status` and `team brief lead`.

## When not to use

- One case, edit or study (`workflows/design-tree.md`).
- Mode `user-directed` (`tools/mode.md`) unless the user asks or began it.

## Inputs

**Lead.** Record the user's words verbatim (`team init --brief FILE`), then changes
(`ledger add user-change TEXT --source WHERE`). Revise your own criteria, assumptions and strategy as depth
changes (`ledger add criterion ... --supersedes ID`). Never rewrite the request.

**Assign the core work** at the start and when a short task grows. Check who edits prescriptions and reruns the
solver. Research and reviews alone leave that work with you. Give one tactical commander the whole coupled route,
including scripts, tuning, failures and candidate history.

**Delegate** via `team task open NAME --mandate TEXT`. Specify the question, authority, budget and when to return
for a decision. Give a fresh helper only the `prompt` from `team brief tactical-commander --task NAME`. It chooses
methods and helpers, suggests extras and leaves `team task handoff` notes. Await completion without polling.
Ask for key results, costs, open decisions and node IDs. Use `node status` and raw evidence to reject candidates
or redirect effort. Close settled tasks and routes.

**Plan routes** (`team route open`, `node solution start NAME`). While user requirements remain unmet and the
user has neither stopped nor redirected work, keep exploring new starts and structures. Vary effort. Stopping a
route does not prove infeasibility. Your criteria cannot delay delivery (`workflows/delivery-depth.md`).

**Review** as work grows. Use `team review start optical` (`workflows/optical-review.md`) or
`team review start mission` (`workflows/mission-review.md`). Give a fresh helper only the `prompt`. Read its
final.md and decide. Each review covers only the work present at its start.

A secretary (`team brief secretary`) organises records, handoffs and succession. You decide strategy.

Back facts with evidence. Label views and metrics (`--layer final|proxy|diagnostic`). See `guides/knowledge.md`.

See `workflows/design-team/hosts.md`. In autonomous mode decide, record assumptions and never wait for input.

## Outputs

- `.os-optics/team/` by the design tree: requirement, ledger, routes, tasks, reviews, briefs, skills.
- A delivered design whose report cites node ids, keeps facts, views and open questions apart, and says what each
  review covered.

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team task open gal-opt --mandate "Optimise Galilean WFE within 2 hours. Return best node and cost at target or limit."
os-optics-kit team brief tactical-commander --task gal-opt
os-optics-kit team review start optical --focus "is galilean worth more effort?"
```

## Limits

- No quotas: how often to review, explore or delegate is your call.
- Isolation and permissions come from the host. Only a fresh helper's review, never yours, is independent
  (`tools/team/record.md`).

## Version

Unreleased — delegate coupled optimisation.

0.6.0: review coverage.
