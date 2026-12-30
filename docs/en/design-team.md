# Design team

For an ablation run see [FAREMA experimental controls](farema.md). The workflow here describes the defaults.

`os-optics-kit team` lets any agent run a long optical design the way a small engineering team would: a resident
lead that owns the user's goal and the strategy, temporary staff that give independent judgement, tactical
commanders that carry out a mandate, and secretaries that keep the records in order. The kit supplies the shared
record, the role cards and the briefs; the agent host supplies the helpers. It works on its own with any agent that
can run shell commands, and OS Optics Agent adds matching helper presets.

Short tasks need none of this: run the design and mark milestones in the [design tree](design-tree.md).
[How work is organised](requirements-and-solutions.md) explains the requirement, its solutions and its nodes,
which the team's record points at.

## Design mode

The user's design mode decides whether an agent adopts the team on its own. It is one setting shared by every
agent host:

| Mode | What the agent does |
| --- | --- |
| Autonomous (自主设计), the default | Leads the design and finishes it on its own. It decides per task how to organise the work: alone for a short task, as a team (record, helpers, independent reviews) when the work is long or hard. |
| User-Directed (用户主导) | Follows the user's direction and starts no team record, helpers or reviews on its own. Every tool, skill and `team` command stays available when the user asks for it. |

In both modes the user's explicit instructions win. There is no separate automatic mode: Autonomous already sizes
the organisation to the task.

```sh
os-optics-kit mode                      # the mode in force and what it asks of the agent
os-optics-kit mode set user-directed    # or: autonomous, 自主设计, 用户主导
os-optics-kit mode clear                # back to the default
```

The setting lives in `~/.os-optics/settings.json` (`$OS_OPTICS_USER_SETTINGS` to move it); a host can override it for
one session with `OS_OPTICS_DESIGN_MODE`. An agent reads it with `os-optics-kit mode` at the start of each new
brief (the skill's first step says so). OS Optics Agent shows the same setting in its workbench header.

### Working unattended (Autonomous)

In Autonomous mode nobody is expected to answer while the design runs, and the user may still step in at any time:
their instructions win. The agent and every helper it starts resolve ordinary ambiguity themselves (the most
reasonable reading, recorded as an assumption, with another reading kept open as a route when it matters), settle
doubt by reasoning, the kit's tools, experiments or independent staff reviews, adapt when a tool, helper or host
capability is missing, and never ask for approval of a plan, result or next step. Difficulty, missing nonessential
detail or an optimisation that missed its target is no reason to stop; a target is called unreachable only with
evidence that a stated limit cannot be met. What only the user may authorise (publishing under their account,
spending, actions outside the design) is left undone and named in the final report, never assumed.

`os-optics-kit mode` reports `interaction`: `unattended` in Autonomous, `interactive` in User-Directed, where the
agent asks the user when a choice is theirs. Every helper brief from `team brief` or `team review start` includes
a "Working unattended" section in both modes, because a helper has nobody to ask; the lead's brief has one in
Autonomous mode. Hosts may also enforce it at runtime: OS Optics Agent, through OS Optics Harness, denies blocking questions to every agent
while the mode is Autonomous.

## The record

Everything lives in `.os-optics/team/` beside the design tree of the requirement the team works on, as an
append-only journal:

| Part | What it keeps |
| --- | --- |
| Requirement | The user's original request, verbatim (`team init --brief FILE`), never rewritten |
| Ledger | User changes and external constraints (with their source), the team's assumptions, criteria and strategies (revisable, each version kept), facts (with evidence), views (interpretations) and methods (with conditions, evidence strength and counterexamples). Metric entries say whether they are the final goal, a proxy or a diagnostic. |
| Routes | Each technical route, its design intent and status (active, paused, stopped). A route works on its own solution of the design tree, by default the solution of the same name, so two routes never write the same line of nodes. Stopping a route records a decision to stop investing, not a proof that it cannot work. |
| Tasks | Delegated work: the mandate, its revisions, handoff notes between instances and the result. A task outlives the helpers that work on it. |
| Reviews | Two-stage independent reviews: `reviews/R1/brief-initial.md`, `initial.md`, `brief-history.md`, `final.md`. The reviewer writes each judgement to a file named after the review and submits it. |
| Skills | Task-scope private skills; project and user scopes live elsewhere (below). |

## Roles

`os-optics-kit team role list` and `team role show ROLE` print the cards.

- **Lead**: owns the root goal, chooses routes and how much effort each gets, keeps exploring new starting points
  while a requirement of the user is unmet (its own criteria do not hold up delivery), delegates by mandate, reads raw results when it chooses, commissions reviews and decides.
- **Optical staff**: an independent review of the routes, the design tree and the physics; proposes new structures
  and experiments, never implements. Optional methods (per-surface diagnosis, fair evaluation of new structures,
  structure mutation, grafting, parameter-space mapping, a diverse archive) are a menu, not a checklist.
- **Mission staff**: an independent check that the team still solves the user's real problem. It judges first from
  the user's words and raw results only, then compares with the team's criteria history and effort allocation.
- **Tactical commander**: carries out one mandate autonomously with the kit's tools and leaves handoff notes.
- **Secretary**: organises records, handoffs and helper succession within the lead's authority; decides no strategy.

## Choosing parallel work

The lead can handle a simple request alone. At launch, on resume and when strategy changes, compare the
value of independent optical starts, layouts and physical assumptions with the cost of pursuing them.
For a beam expander, separate commanders could explore Galilean and Keplerian layouts in parallel.
Give each its own solution and records. Keep each prescription, scripts, solves and candidate history
together through tuning. Research and reviews alone leave the design work unassigned.

Read available helper slots, CPU, memory, load, running jobs, model limits and user budget where known.
When compute is busy, prepare designs concurrently and stagger solves. With few slots, prioritise the
most informative route. Proceed with available evidence if capacity is unknown. As results arrive, work
stalls or capacity changes, expand, pause or replace work without waiting for all routes. Use reviews,
secretaries and further delegation when useful.

## Briefs

`team brief ROLE [--task NAME]` and `team review start optical|mission` write the starting prompt for a fresh
helper from the record and return one line, `prompt`, to give it. The lead never retells its own conclusions to a
reviewer. A review's first-stage brief withholds the team's criteria, views and rankings (the `withheld` field says
which), and `team review history ID` is refused until the first judgement is submitted. The read is journaled,
and the final judgement is refused (`HISTORY_NOT_READ`) until its writer has read the history. Starting the same
review again (same kind, focus, conversation, basis, mandate and inputs, no judgement yet) returns it with `reused: true`, so a retry
opens no duplicate.

`path` is relative to the workspace. `prompt` names the brief by its full path, so a helper that works in another
folder can open it. The reviewer writes its judgements to files named after the review and submits them:

```sh
os-optics-kit team review submit R1 R1-initial.md --stage initial
os-optics-kit team review history R1
os-optics-kit team review submit R1 R1-final.md --stage final
```

With one common name such as `initial.md`, two reviewers in one folder overwrite each other's file. `team review
submit` therefore refuses a text that another review already holds (`REVIEW_JUDGEMENT_DUPLICATE`, `review` names it).
Submitting the same text to the same review again returns the recorded submission with `repeated: true`.

### Freeze the inputs to a review

In an initialized workspace, put the anonymized files in `blind/` and the material for stage two in `reveal/`.
Use dedicated directories under the workspace, with ordinary files only. The caller chooses and redacts the
contents. Kit copies every file, including names and metadata inside files. It refuses links and workspace records.

1. The lead runs `os-optics-kit team review start mission --inputs blind`. The returned `visible.directory`
   holds the brief and the copied inputs. `visible.files` maps their relative paths to SHA-256. Give the reviewer
   only the prompt and read-only access to this view. The initial brief omits the tree and team history.
2. The reviewer submits the initial judgement. The lead can now release the additional material with
   `os-optics-kit team review history R1 --inputs reveal`. Use the actual review ID. The reviewer requests
   `team review history R1` under its own identity before submitting its final judgement. Each reader gets the
   same second view. A re-read never adds files.
3. `os-optics-kit team review audit R1 --compare delivery` checks both views, their briefs and judgements.
   `changes` lists files added, missing or modified in the original directories. Optional `--compare` lists
   delivery files whose relative name and bytes match neither input set in `outside_scope`. A late table needs
   a new review. The old `final_scope_sha256` still identifies the original scope and initial judgement.

`team status` and the audit report `input_state` separately from reviewer independence and design changes.
`pending` means no final judgement, `unchanged` means the frozen input sets still match, `changed` flags source
drift, and `invalid` flags damaged evidence. A missing or replaced brief blocks submission. Without `--inputs`,
new reviews freeze the briefs and judgements only (`briefs-only`). Older reviews remain `untracked`.

**Host responsibilities.** Mount only the current views, keep the original workspace inaccessible and broker
the two reviewer commands. Set `OS_OPTICS_REVIEW_DIR` to the returned absolute `review_dir` in the broker.
The reviewer can then request only that review's released history and submit the host-staged
`inbox/initial.md` or `inbox/final.md` under that directory. Team records and standard node commands are
refused. Run the lead's release outside this binding. Restrict other tools, file access and environment changes
in the host. These checks cannot enforce OS permissions or prove what a person read.

## Who did what

When the agent host attests the writer in each command's environment (`DSH_SESSION_ID`, and optionally
`DSH_OSO_ROOT_SESSION_ID`, `DSH_OSO_PARENT_SESSION_ID`, `DSH_OSO_PRESET`, `DSH_OSO_AGENT_NAME` and
`DSH_OSO_CONTEXT` = `root`, `fresh` or `fork`), every journal event records it as `actor`. Any host may set these;
OS Optics Agent does. `team status` then reports for each review (`observations.reviews`) who opened it, who
submitted it, the order of its steps and whether it was independent, with the problems found: `self-review`,
`inherited-context` (a helper that inherited the lead's conversation), `reviewer-changed`, `history-not-read`,
`not-staff-reviewer` (the writer's preset is not `os-optics-staff`), `other-conversation` (the writer is not a
helper of the opener's conversation), `context-not-fresh`, `reviewer-not-fresh` (the writer did other work in the
record before or during the review, such as another review), or, with `independent: null`, `unattested` on a host
that attests nothing and `attestation-incomplete` when the preset, context or conversation is missing. Each review
also reports `commits_since_start` and `mandate_changes_since_start` (with the ledger ids in `mandate_changes`): a
requirement, user change, constraint or criterion recorded or superseded after the review opened means the review
no longer covers the current goal. `project_changes_since_start` counts the commits since then whose Project differs
from the reviewed one (`basis.project_hash`): a review covers the current design while it is 0 (when it is null,
`commits_since_start` must be 0) and `mandate_changes_since_start` is 0. The count of Project changes stays above 0
after a change was undone; `head_is_reviewed_project` then says that the newest node holds the reviewed Project again. These are facts
for the lead and the deliverable, not a gate: a review with problems stays in the record, it just does not count as
independent.

The short summary for the last review of each kind, beside `last_review`, has `commits_since_review` (design commits
only) and `mandate_changes_since_review`. A mandate change means that the review did not see the current goal. It says
nothing against the calculations: a recorded result stays what it was.

## A session

```sh
os-optics-kit team init --brief request.md
os-optics-kit team ledger add criterion "RMS wavefront error at 633 nm" --layer final
os-optics-kit team route open galilean --intent "negative first group, shortest length"
os-optics-kit node solution start galilean --title "Galilean"   # the route's solution in the design tree
os-optics-kit team task open gal-opt --mandate "drive galilean to the WFE goal; stop if it plateaus"
os-optics-kit team brief tactical-commander --task gal-opt      # give the returned prompt to a fresh helper
os-optics-kit team review start optical --focus "is galilean worth more effort?"
os-optics-kit team status                                       # observations, no thresholds
os-optics-kit node status                                       # solutions, milestones, metrics
```

## On different hosts

| Host capability | Use |
| --- | --- |
| Helpers with a fresh context | Give each helper only the `prompt`. Best for reviews. |
| Helpers that inherit the conversation | Start reviews in a new session if possible; otherwise note that the review is not fully independent. |
| No helpers | Start a new session with the `prompt`, or play the role yourself and mark the review not independent. |
| Tool restrictions per helper | Staff: read-only tools; commanders: what the mandate needs; secretaries: may start helpers. |

OS Optics Agent ships an OS Optics lead preset and helper presets for the roles (`os-optics-staff`,
`os-optics-commander`, `os-optics-secretary`), so there the briefs go to helpers that already have the right tools.
The kit cannot enforce isolation by itself.

## Private skills

For a method, `--node REF` verifies and pins the evidence node in the team's tree. `--rule VERSION` records
the historical evaluation rule for replay. The private skill carries both with the method's conditions,
strength and counterexamples. Reusing the method changes neither the design's physical ancestry nor its goals.

What the team learns belongs to the user. `team ledger add method` records a lesson with its conditions, evidence
strength and counterexamples; `team skill new NAME --scope task|project|user` turns lessons into a skill with
provenance, and `team skill promote` widens its scope:

- task: `.os-optics/team/skills/`;
- project: `.os-optics/skills/` (OS Optics Agent reads it; copy or link it for other hosts);
- user: `$OS_OPTICS_USER_SKILLS`, default `~/.os-optics/skills` (point it at your host's user skills folder).

Kit upgrades never touch private skills and nothing publishes them; contributing one publicly is the user's choice
(`contrib`).

Reference pages: `os-optics-kit skills show team`, `skills show design-team`, `skills show optical-review`,
`skills show mission-review`, `skills show knowledge`.
