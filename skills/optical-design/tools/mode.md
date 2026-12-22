---
name: mode
description: Read the design mode, interaction and any FAREMA trial controls at each new request.
version: 0.3.0
command: os-optics-kit mode
requires: none
kind: tool
---

# mode

## When to use

- At each new request run `os-optics-kit mode`. Follow `interaction`, `guidance` and any `farema.effective`
  controls before the defaults below. Never change the trial or restore a disabled component.
- The user asks to change how much you do on your own: `mode set autonomous|user-directed`; in OS Optics Agent,
  point them to Design mode in the workbench header (its sandbox refuses `mode set` unless they chose Full access).

## When not to use

- A helper working from a `team brief`: follow the brief; the mode is for the agent the user talks to.
- The user just told you how to work on this task: their words win.

## Inputs

- `mode` or `mode show`: the mode in force.
- `mode set MODE`: save MODE (`autonomous`, `user-directed`, `自主设计`, `用户主导`), only when the user asks.
- `mode clear`: remove the saved setting; autonomous applies.

The mode in force: `OS_OPTICS_DESIGN_MODE` (host session override), else `design_mode` in
`$OS_OPTICS_USER_SETTINGS` (default `~/.os-optics/settings.json`), else `autonomous`. A non-mode value is ignored
(a warning).

## Outputs

One JSON line: `mode`, `interaction` (`unattended`, `interactive`), `label` (`en`, `zh`), `source` (`env`, `user`, `default`), `settings` (the
file), `guidance`, optional `note` and `warnings`; `set` adds `saved` (not for `autonomous` with nothing saved: no write).

### Modes

| Mode | What you do |
| --- | --- |
| `autonomous` (自主设计) | Lead the design. Work alone on short tasks. For long or hard tasks use the design team (`workflows/design-team.md`). |
| `user-directed` (用户主导) | Follow the user's direction. Suggest a team when useful. Start records, helpers or reviews only at their request. Resume records they started. |

### Working unattended (autonomous)

Nobody waits to answer, yet the user may step in anytime; their instructions win.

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

- The mode blocks no command. Refusals (exit 4, `{"error"}` on stderr): `ARGUMENTS_INVALID` (not a mode);
  `SETTINGS_UNREADABLE` (nothing written); `WRITE_DENIED`: in
  OS Optics Agent tell the person (workbench header, `workflows/design-team/hosts.md`); elsewhere a settings file
  you may write.

## Version

0.3.0 adds trial controls. 0.2.1: default not written. 0.2.0: `interaction`; working unattended. 0.1.0: first version.
