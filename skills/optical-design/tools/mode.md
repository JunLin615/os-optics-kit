---
name: mode
description: The user's design mode, shared by every agent host - autonomous (自主设计, default) leads and adopts the design team when the work is long or hard; user-directed (用户主导) follows the user and starts no team on its own; every tool stays available. Read it at each new user request.
version: 0.2.0
command: os-optics-kit mode
requires: none
kind: tool
---

# mode

## When to use

- At the start of each new user request, before deciding how to organise the work: `os-optics-kit mode`.
- The user asks to change how much you do on your own: `mode set autonomous|user-directed`.

## When not to use

- You are a helper working from a `team brief`: follow your brief; the mode is for the agent the user talks to.
- The user has just told you how to work on this task: their words win in both modes.

## Inputs

- `mode` or `mode show`: the mode in force.
- `mode set MODE`: save the user's setting. MODE is `autonomous` or `user-directed` (also `自主设计`, `用户主导`).
  Change it only when the user asks.
- `mode clear`: remove the saved setting; autonomous applies.

The mode in force: `OS_OPTICS_DESIGN_MODE` (a host's session override), else `design_mode` in
`$OS_OPTICS_USER_SETTINGS` (default `~/.os-optics/settings.json`), else `autonomous`. A value that is not a mode is
ignored with a warning.

## Outputs

One JSON line: `mode` (in force), `interaction` (`unattended` or `interactive`), `label` (`en`, `zh`), `source` (`env`, `user` or `default`), `settings` (the
file), `guidance`, optional `note` and `warnings`; `set` adds `saved`. `team status` also reports `design_mode`.

### Modes

| Mode | What you do |
| --- | --- |
| `autonomous` (自主设计) | Lead and finish the design on your own. Decide per task how to organise it: alone for a short task; for a long or hard one adopt the design team (`workflows/design-team.md`): record the requirement, delegate to helpers, commission independent reviews. |
| `user-directed` (用户主导) | Follow the user's direction. Do not start a team record, helpers or independent reviews on your own; suggest them when they would help; resume a team record the user started. Every tool, skill and `team` command stays available when the user asks. |

### Working unattended (autonomous)

Nobody waits to answer, yet the user may step in at any time and their instructions win.

- Do not ask for confirmation, approval of a plan, result or next step, clarification or a choice; never wait.
- Settle ordinary ambiguity: take the most reasonable reading, record it as an assumption, keep another reading as a
  route when it matters. Resolve doubt by reasoning, tools, experiments or staff reviews.
- A missing tool, helper or host capability: adapt and go on. Difficulty, missing nonessential detail or a missed
  target is no reason to stop; call a target unreachable only with evidence that a stated limit cannot be met.
- Leave undone, and name in your report, only what the user alone may authorise (publishing, spending).

In `user-directed`, ask the user when a choice is theirs. In both modes the user's explicit decisions win;
label your own thresholds, rankings and shortlists as assumptions.

## Minimal example

```sh
os-optics-kit mode
os-optics-kit mode set user-directed
```

## Limits

- The mode guides you; it blocks no command. Refusals: `ARGUMENTS_INVALID` (not a mode), `SETTINGS_UNREADABLE`
  (the settings file cannot be read, is not a UTF-8 JSON object or belongs to another schema; nothing is written); exit 4 with `{"error": ...}` on stderr.

## Version

0.2.0: `interaction`; working unattended. 0.1.0: first version.
