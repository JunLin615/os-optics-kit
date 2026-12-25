---
name: mission-review
description: An independent mission review: does the design work still serve the user's root goal? Staff judge first from the user's own words and the raw results only, then compare with the team's criteria history, resource allocation and opportunity cost, and recommend; the lead decides.
version: 0.2.1
command: os-optics-kit team review
requires: none
kind: workflow
---

# mission-review

Check `farema.effective.mission_review` in `os-optics-kit mode` when present. Skip this review for `off`.
With `full_history`, use the supplied record from the start and keep both judgements with a history reread.
The initial withholding instructions below apply only to `staged`, the default.

## When to use

- A long design has been optimising a stand-in for the goal for a while, the team's criteria have changed, or a
  route is taking most of the effort; especially before the lead declares the goal met or out of reach.
- You are the reviewer and were given a mission-review brief.

## When not to use

- Judging the optics of a route: `workflows/optical-review.md`.
- A short task with one obvious goal: read the request again yourself.

## Inputs

**Lead.** `team review start mission [--focus TEXT]` (a focus waits for stage two); start a helper with a fresh, near-empty context and give it
only the returned `prompt` (`workflows/design-team/hosts.md`). Do not add your explanation of why the work is
going the way it is: that is what the review must not inherit.

**Reviewer, stage one.** Your brief holds only your duty, the user's original requirement verbatim, the changes
the user confirmed and explicit external constraints, and pointers to the raw material. You may read Projects,
raw results and evaluation conditions (`node show REF --project`, `summary RUN`). Do not read the team's records
or commit messages yet; solution names are the team's labels too. Judge independently: what is the user's real
problem, what would count as solving it, which design directions and results serve it, what is missing. Submit
`team review submit ID FILE --stage initial`, FILE named after the review: reviewers may share a folder.

**Reviewer, stage two.** `team review history ID`: criteria versions and their sources, assumptions, strategies,
views, route notes and effort spent. Compare: where the team's criteria drifted from the user's words, which
explanations hold, how effort was allocated and what it cost in routes not tried. Recommend; submit
`--stage final`.

**Lead, after.** Decide. A criterion you change is superseded, not deleted (`ledger add criterion ... --supersedes
ID`); the user's requirement is never rewritten. If the review shows the goal itself is unclear: in design mode
`autonomous`, take the most reasonable reading, record it as an assumption with the alternatives and keep a route
open for another reading; in `user-directed`, ask the user.

## Outputs

- `reviews/RN/initial.md` (the independent judgement) and final.md (the comparison and recommendations).

## Minimal example

```sh
os-optics-kit team review start mission
# reviewer:
os-optics-kit team review submit R4 R4-initial.md --stage initial
os-optics-kit team review history R4
os-optics-kit team review submit R4 R4-final.md --stage final
```

## Limits

- The kit refuses `history` before `initial`, but cannot stop a reviewer from reading files; a fresh context and
  the host's limits do.
- The review recommends; strategy and any change of criteria stay with the lead, requirements with the user.

## Version

0.2.1: file names carry the review ID.
