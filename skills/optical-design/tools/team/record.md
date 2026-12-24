# team: who did what, and independent reviews

## The actor of every event

Each line of `.os-optics/team/journal.jsonl` carries `actor` when the agent host attests the writer in the
command's environment (`workflows/design-team/hosts.md`): `session`, and when known `root`, `parent`, `preset`,
`name` and `context` (`root`, `fresh` or `fork`). Without it the event has no `actor`: the writer is unattested.
The values are the host's word: a guard against mistakes, not a security boundary.

## A review's record

- `review start` journals who opened it. While a review of the same kind and focus that the same conversation opened
  has no judgement yet, a repeated start returns it with `reused: true` and journals nothing: a retry never opens a
  duplicate. Another conversation's question opens its own review.
- `review history ID` journals the read (`review-history`). The final judgement is refused with `HISTORY_NOT_READ`
  until its writer has read the history (reviews opened by kits before 0.9 keep the old rule).
- The reviewer does all three steps itself: initial, history, final.

## `status`: `observations.reviews`

One entry per review, facts only:

| Field | Meaning |
| --- | --- |
| `stage` | `pending`, `initial` or `final` |
| `started_by`, `reviewer` | `{session, root, preset, context, name}` of who opened it and who submitted its judgement (`root`, the conversation, only when the host attested it), or null |
| `sequence` | the steps in the order they happened, `start>initial>history>final` for a complete review |
| `independent` | true, false, or null when the record lacks the evidence (no judgement yet, or a problem below marked *unknown*) |
| `problems` | `self-review` (the opener or its conversation submitted), `inherited-context` (a `fork` helper), `reviewer-changed`, `history-not-read`, `not-staff-reviewer` (preset is not `os-optics-staff`), `other-conversation` (not a helper of the opener's conversation), `context-not-fresh` (not a freshly started helper), `reviewer-not-fresh` (it wrote anything other than this review's steps before or during it: other work, another review, history it read for another review), `unattested` and `attestation-incomplete` (*unknown*: no actor, or one lacking preset, context or conversation) |
| `commits_since_start` | design-tree commits after the review opened |
| `project_changes_since_start` | of those, how many hold a Project other than `basis.project_hash`: after a design change later report commits count too, a commit restoring the reviewed Project counts 0; null when unknown |
| `head_is_reviewed_project` | whether the newest node on the reviewed line holds the reviewed Project, also after undone changes; null when unknown |
| `mandate_changes_since_start`, `mandate_changes` | how many, and which, ledger entries since the review opened changed what the design must achieve: a requirement, user change, constraint or criterion, added or superseded |

A review is independent only when one fresh `os-optics-staff` helper, started by the host in the opener's
conversation, wrote all its steps, read the history itself and did nothing else in the record before. A review with
problems stays in the record; it is not an independent review. Independence says who reviewed; a review covers the
current design while `project_changes_since_start` is 0 (when it is null, `commits_since_start` must be 0) and
`mandate_changes_since_start` is 0. The compact `commits_since_review` and `mandate_changes_since_review` count both
since the last review of each kind. A stale review says nothing against a calculation.
