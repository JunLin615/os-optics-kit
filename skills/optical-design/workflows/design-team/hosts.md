# design-team: on your host

The kit writes the briefs and keeps the record; the host decides how a helper starts and what it may touch. Use the
strongest option your host offers and report which one.

In OS Optics Agent, the Design mode setting in the workbench header is the user's `os-optics-kit mode`.

## Starting a helper

| Your host can | Do this |
| --- | --- |
| start a helper with a fresh, empty context | give it only the `prompt` from `team brief` or `team review start` |
| only start helpers that inherit your conversation | for a review, prefer a new session; else tell it to disregard the conversation and say so in final.md |
| not start helpers | start a new session or conversation with the `prompt` yourself if the host lets you; otherwise play the role yourself and mark the review not independent. In autonomous mode, never leave it to the user |

A helper that records designs gets its own solution (`workflows/design-tree/parallel.md`): in OS Optics Agent
it calls the `requirement` tool, action `solution`; elsewhere `node solution start NAME`, and pass it the name
returned.

A review's independence comes from the reviewer not seeing your reasoning. The brief already withholds the team's
criteria and views for stage one; an inherited context would undo that.

## Limiting what a helper may do

- Staff think: give them reading, search and the kit's read-only commands, not file editing.
- A commander needs the tools of its mandate; a secretary may also start helpers.
- Where the host has named agent definitions, `os-optics-kit team role show ROLE` prints a card you can store as
  one; the `prompt` still carries the project's brief.
- The kit cannot enforce any of this. OS Optics Agent applies it through presets (not a security sandbox: staff
  keep the shell): run the session with the OS Optics lead preset, start each helper with the `subagent` tool's
  `agent_preset` set to `os-optics-staff` (no file editing, no delegation), `os-optics-commander` or
  `os-optics-secretary`, and give it the `prompt`. Helpers may start their own, as deep as the host allows.

## Who did what

The kit records each event's writer (`tools/team/record.md`) when the host sets, in every command's environment,
`DSH_SESSION_ID` (the agent's session; required) and optionally `DSH_OSO_ROOT_SESSION_ID` (its top-level
conversation), `DSH_OSO_PARENT_SESSION_ID`, `DSH_OSO_PRESET`, `DSH_OSO_AGENT_NAME` and `DSH_OSO_CONTEXT`
(`root`, `fresh` or `fork`). OS Optics Agent sets them. Without them reviews are unattested: say
so instead of calling them independent. With them, a review counts as independent only when a fresh
`os-optics-staff` helper of the opener's conversation, which did nothing else in the record, wrote all its steps.

## Long work across sessions

- A new lead instance starts with `team brief lead` (the requirement, routes, open tasks, reviews) and
  `node status` (solutions, milestones).
- A commander that runs out of room writes `team task handoff NAME FILE`; its successor's brief includes it.
- After a restart, message a helper that still holds its task before starting another; record an instance's end
  (`team task instance NAME LABEL --end`) before replacing it.

## Where private skills live

- `task` scope: `.os-optics/team/skills/`, for this requirement only.
- `project` scope: `.os-optics/skills/`, read by OS Optics Agent; elsewhere copy or link it into the host's project
  skills folder.
- `user` scope: `$OS_OPTICS_USER_SKILLS` (default `~/.os-optics/skills`); point it at your host's user skills folder
  to have every project see them.
