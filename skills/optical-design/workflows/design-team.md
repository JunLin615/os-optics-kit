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

- Complex designs or repeated optimisation.
- Resume with `team status` and `team brief lead`.

## When not to use

- One case, edit or study (`workflows/design-tree.md`).
- Mode `user-directed` (`tools/mode.md`) unless the user asks or began it.

## Inputs

**Lead.** Record the user's words verbatim (`team init --brief FILE`), then changes
(`ledger add user-change TEXT --source WHERE`). Revise criteria as needed
(`ledger add criterion ... --supersedes ID`). Never rewrite the request.

**Size the team** at launch, on resume and when plans change. Compare independent starts, structures and
physical assumptions against the next best use of effort. Consider parallel mandates for promising routes.
Research, calculations and reviews alone leave design with you. Keep coupled tuning with its commander
(scripts, prescription, solves, failures and candidates). Use separate solutions and records per route.

Check host slots, CPU, memory, load, active jobs, model limits and user budget where known. Plan heavy solves
separately. On stalls, results or capacity changes, add, pause, replace or stagger work as useful.

**Delegate** via `team task open NAME --mandate TEXT`. Set scope, budget, authority and return point.
Give a fresh helper only the `prompt` from `team brief tactical-commander --task NAME`. It chooses methods and helpers.
Use `team task handoff` for succession. Act on returns as they arrive.
Ask for key results, costs, open decisions and node IDs. Use `node status` and raw evidence to reject candidates
or redirect effort. Close settled tasks and routes.

**Plan routes** (`team route open`, `node solution start NAME`). While user requirements remain unmet and the
user has neither stopped nor redirected work, keep exploring new starts and structures. Vary effort. Stopping a
route does not prove infeasibility. Your criteria cannot delay delivery (`workflows/delivery-depth.md`).

**Review** as needed. Use `team review start optical` (`workflows/optical-review.md`) or
`team review start mission` (`workflows/mission-review.md`). Give a fresh helper only the `prompt`. Read its
final.md and decide. Each review covers only the work present at its start.

Use a secretary for records as needed.

Back facts with evidence. Label views and metrics (`--layer final|proxy|diagnostic`). See `guides/knowledge.md`.

See `workflows/design-team/hosts.md`. In autonomous mode decide, record assumptions and never wait for input.

## Outputs

- `.os-optics/team/` by the design tree: requirement, ledger, routes, tasks, reviews, briefs, skills.
- Design report with node ids, facts, views, open questions and review scope.

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team task open gal-opt --mandate "Optimise Galilean WFE within 2 hours. Return best node and cost at target or limit."
os-optics-kit team brief tactical-commander --task gal-opt
```

## Limits

- No staffing or route quotas.
- Isolation and permissions come from the host. Only a fresh helper's review, never yours, is independent
  (`tools/team/record.md`).

## Version

os-optics-kit 0.11.0: size parallel work by value and capacity.

0.6.0: review coverage.
