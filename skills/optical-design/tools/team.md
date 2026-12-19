---
name: team
description: The design team record in .os-optics/team/: the user's requirement verbatim, a ledger that keeps user requirements, team criteria, facts, views and methods apart, routes, delegated tasks with handoffs, kit-written role briefs, two-stage independent reviews and private skills.
version: 0.2.0
command: os-optics-kit team
requires: none
kind: tool
---

# team

## When to use

- A long or open-ended design run as a team: `workflows/design-team.md` says how; here are the commands.
- Starting a fresh helper without handing it your conclusions: `team brief ROLE` writes its prompt from the record.

## When not to use

- A short task: the design tree alone is the record (`workflows/design-tree.md`).
- Design history and metrics: `tools/node.md`; the record points at nodes.

## Inputs

- `init --brief FILE | --text TEXT`: the user's original request, verbatim, once.
- `ledger add KIND TEXT|--file F`: `user-change`, `constraint` (need `--source`; only another such entry may
  `--supersedes` them), `assumption`, `criterion`, `strategy` (the team's, revisable), `fact` (needs
  `--evidence REF`), `view`, `method` (needs `--conditions`, `--strength anecdotal|observed|paired|controlled`,
  optional `--counterexample`). `--layer final|proxy|diagnostic` marks what a metric entry stands for.
  `ledger list [--kind K] [--all]`.
- `route open NAME --intent TEXT [--branch B]`, `route set NAME --status active|paused|stopped --reason TEXT`,
  `route note NAME TEXT [--spent TEXT]`.
- `task open NAME --mandate TEXT [--role ROLE]`, `task mandate|close NAME TEXT`,
  `task handoff NAME FILE [--instance LABEL]`, `task instance NAME LABEL --start|--end`.
- `role list|show ROLE`: lead, optical-staff, mission-staff, tactical-commander, secretary.
- `brief ROLE [--task NAME] [--focus TEXT] [--out FILE]`; mission staff: `review start`.
- `review start optical|mission [--focus TEXT]`, `review submit ID --stage initial|final FILE`, `review history ID`.
- `skill new NAME --scope task|project|user --description TEXT (--method TEXT | --from ID...)`, `skill list`,
  `skill show NAME`, `skill promote NAME --to project|user`.
- `status`. All take `--workspace DIR`.

## Outputs

- `.os-optics/team/`: `journal.jsonl` (append-only), `files/` (archived texts by SHA-256),
  `briefs/`, `reviews/RN/` (brief-initial.md, initial.md, brief-history.md, final.md), `skills/`.
- `brief` and `review start`: `path`, `tokens`, `withheld` (what stage one leaves out) and `prompt`, the one line
  to give the new instance. `review history` is refused before the initial judgement.
- `status`: observations (commits since each review, routes, unrouted solutions, requirement
  counts by origin, open tasks, `design_mode`, `reviews`); no thresholds. A stopped route is not infeasible.
- Writers (`actor`), reused starts, `HISTORY_NOT_READ`, independence: `tools/team/record.md`.
- Exit 0; 4 refused: `TEAM_NOT_FOUND`, `SOURCE_REQUIRED`, `EVIDENCE_REQUIRED`, `SKILL_EXISTS`, ...

## Minimal example

```sh
os-optics-kit team init --brief request.md
os-optics-kit team route open keplerian --intent "two positive groups, real focus"
os-optics-kit team task open kep-opt --mandate "reach the WFE goal on route keplerian"
os-optics-kit team brief tactical-commander --task kep-opt
os-optics-kit team review start mission
```

## Limits

- The record organises; it decides nothing and computes no metric.
- Private skills are never published; user scope is `$OS_OPTICS_USER_SKILLS` (default `~/.os-optics/skills`).

## Version

0.2.0: who did what (`tools/team/record.md`). 0.1.0: first version.
