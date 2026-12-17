# team: who did what, and independent reviews

## The actor of every event

Each line of `.os-optics/team/journal.jsonl` carries `actor` when the agent host attests the writer in the
command's environment (`workflows/design-team/hosts.md`): `session`, and when known `root`, `parent`, `preset`,
`name` and `context` (`root`, `fresh` or `fork`). Without it the event has no `actor`: the writer is unattested.
The values are the host's word: a guard against mistakes, not a security boundary.

## A review's record

- `review start` journals who opened it. While a review of the same kind and focus has no judgement yet, a repeated
  start returns it with `reused: true` and journals nothing: a retry never opens a duplicate.
- `review history ID` journals the read (`review-history`). The final judgement is refused with `HISTORY_NOT_READ`
  until its writer has read the history (reviews opened by kits before 0.9 keep the old rule).
- The reviewer does all three steps itself: initial, history, final.

## `status`: `observations.reviews`

One entry per review, facts only:

| Field | Meaning |
| --- | --- |
| `stage` | `pending`, `initial` or `final` |
| `started_by`, `reviewer` | `{session, preset, context, name}` of who opened it and who submitted its judgement, or null |
| `sequence` | the steps in the order they happened, `start>initial>history>final` for a complete review |
| `independent` | true, false, or null when unattested |
| `problems` | `self-review` (the opener or its conversation submitted), `inherited-context` (a `fork` helper), `reviewer-changed`, `history-not-read`, `unattested` |
| `commits_since_start` | design-tree commits after the review opened |

A review with problems stays in the record; it is not an independent review. `last_review` keeps its shape.
