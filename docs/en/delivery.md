# Deliver and replay a set of designs

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/delivery.md)

Use `node portfolio` to keep a set of complete native Projects for one requirement. A single designer can
use it with team tools off. The [design tree](design-tree.md) keeps the alternatives, source cases and
their ancestry. One ordered `delivery.json` under that tree determines active membership. Marks, changes
to the current solution, a full set and edits to the set never end a run.

## Keep an editable set

Start from any design and add, replace or remove others. Nothing else is required.

```sh
os-optics-kit node commit cases/achromatic-imaging/project.json --workspace run-set
os-optics-kit node portfolio init HEAD --workspace run-set
os-optics-kit node portfolio list --workspace run-set
os-optics-kit node portfolio export --out run-set/designs --projects --workspace run-set
```

Each option of `init` works without the others, except that a host needs a budget to meter against:

| Option | Adds |
| --- | --- |
| `--capacity N` | A largest number of active designs. Default: no limit |
| `--budget-us N` | An optical CPU allowance and its percentage cuts. Every edit then needs `--spent-us`, unless a host meters it. Default: none |
| `--host ID --meter host` | [Independent metering](#connect-a-host-or-a-team) of that allowance |
| `--arm`, `--public` | [Team rights and reviews](#connect-a-host-or-a-team). Default: one designer |
| `--task NAME` | A short name in the ledger. Default: `delivery` |

Without a budget, `export` writes the active designs at any time and `snapshots` stays empty, because a
percentage has nothing to refer to. The rest of this page adds a budget.

Without a host or a team arm there is one designer, whichever session does the work. Any session can read and edit the
set, and the ledger records which one did. The set restricts no other command. Separate actors and
reviewer isolation start with `--host`, `--arm B1` or `--arm Full`.

### Recover a historical development export

If `list` and ledger replay succeed but `export` reports `PROJECT_CHANGED` with a physical key mismatch,
check the builds that issued the set. Some development builds before [#436](https://github.com/JunLin615/os-optics-kit/pull/436)
counted import loss notes in the physical key. A new reader can therefore reject even a single unchanged
imported prescription. Replay verifies the recorded history. Export also checks the recovered Projects.

Keep the original workspace intact. In a copy, restore the issuing Kit and Engine revisions with the same
catalog, then export to a fresh directory. Keep the original membership, ledger, notices and measurement
references together. Never edit keys or merge historical entries. If the issuing environment is unavailable
or verification still fails, retain the refusal and investigate the differing inputs.

## Start from one removable seed

In a source checkout with Kit and Engine available, use a new workspace. This example has two slots and
one second of **illustrative** optical CPU. The initial member occupies one slot at revision zero.

```sh
os-optics-kit node commit cases/achromatic-imaging/project.json --workspace run-delivery
os-optics-kit node portfolio init HEAD --task example --capacity 2 --budget-us 1000000 --workspace run-delivery
os-optics-kit node portfolio list --workspace run-delivery
```

Continue the same example in Python. Move the detector by 0.01 mm, keep the original available for recovery
and close early. The counters here are supplied by the caller.

```python
from pathlib import Path
from os_optics_kit import tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay

folder = Path("run-delivery")
p = Portfolio(workspace=folder)
seed = p.list()["keys"][0]
doc = wc.read_json("cases/achromatic-imaging/project.json")
doc["observations"][0]["pose"]["position_mm"][0] += 0.01
file = wc.write_json(folder / "candidate.json", doc)
node = tree.commit(file, workspace=folder)["node_id"]
added = p.add(node, expect=0, spent_us=200000)
p.remove(seed, expect=1, spent_us=500000)
p.restore(seed, expect=2, spent_us=600000)
p.close(expect=3, spent_us=700000)
out = p.export(folder / "closed", projects=True)
view = replay(wc.read_json(folder / "closed/ledger.json"), head=out["head"])
assert view["snapshots"]["50"]["keys"] == added["after"][1:]
assert len(view["snapshots"]["100"]["keys"]) == 2
```

```sh
os-optics-kit node portfolio snapshot --cuts 25 50 75 100 --workspace run-delivery
os-optics-kit node portfolio replay run-delivery/closed/ledger.json
```

| Operation after `node portfolio` | Effect |
| --- | --- |
| `list` | Current revision, active `keys` and members, historical keys, task, assignments and counters |
| `add REF` | Resolve a node, solution or `HEAD` and append one distinct prescription |
| `remove KEY` | Leave the recoverable design in history |
| `replace KEY REF` | Change a slot in one transaction, even at capacity |
| `restore KEY` | Verify and append a previously delivered design |
| `close` | End delivery when calls and authorized work have settled |
| `snapshot --cuts 25 50 75 100` | Include the original seed at zero and the last effective revision at each requested percentage |
| `export --out DIR --projects` | Write the ledger, analyst membership and separate prescription queue to a new directory. Close a budgeted run first |

For each edit after issue, including closure, supply `--expect REVISION`. Under a budget add
`--spent-us CUMULATIVE_CPU` in integer microseconds. With a host leave it out: the ledger takes the reading of the
host's receipts, which a running job can raise between two commands. A value that differs from it is refused. Use the same `--workspace` and optional `--requirement`. With separate actors, only the
designer or lead can edit. The tree lock serializes resolution and publication. Read `list` again after
`REVISION_CHANGED`. A rejected operation has exit 4, an error code and, when recorded, an event ID.
It changes neither membership nor revision. At equal CPU the later accepted sequence wins. The zero
reference always stays the issue-time seed. While a run is open, a cut is unknown (`keys: null`) until
the CPU reading has passed it, because another edit can still land at an equal reading.
A known empty set has `keys: []`. Early termination carries the last effective state forward.
Selection must stay below the allowance. Without a host, `close` accepts the true final reading even when
it exceeds the allowance. `spent_us` keeps it and `stop_spent` takes the cuts at the original allowance.

The identity covers physical data including glass, apertures, stop, sensor, placement and configurations.
A renamed file, a changed target or the opposite sign of a pose quaternion cannot add a second copy.
Neither can other local IDs, another list order, an unused definition or an Engine default written out.
One order does count: under `FLOAT_BY_STOP` or `IMAGE_F_NUMBER` the Engine follows the optics as listed.
The Project retains catalog fact provenance. Changing only how a value was established leaves the key unchanged.
For the same refractive stack, imports declaring different model validity ranges share one slot.
The model range still limits available measurements. Material and coating data belong to the key.
So does the `approximations` list of a model: it declares how the lens is simulated, and the Engine traces an opaque glass
rim because of one of its entries. Keep the list unchanged when you edit something else.
Keep catalog pins, source licenses and required notices with the node. All configurations must lower
and resources must match. Tree garbage
collection retains delivery nodes and ancestry. The native Project in history remains editable by
checking it out and committing a new node.

## Connect a host or a team

Choose `--arm B0` (default), `B1` or `Full` at issue. [FAREMA process controls](farema.md) remain in
force across the run. No L0–L3 preset is redefined. All arms have the same optical operations.

| Arm | Rights |
| --- | --- |
| B0 | One `designer`, one inference call at a time, parallel numerical jobs |
| B1 | `lead`, `lens-designer`, `imaging-optimizer` and `assembly-verifier` share history, with one current instance per post |
| Full | The same four starting posts, plus lead-controlled new posts, task reassignment and optional optical and mission reviews |

`--instance` defaults to `local` outside a host. A bound `DSH_SESSION_ID` takes precedence. For each
operation pass `node portfolio event OP --data JSON` or use `p.event(op, data, causes=(event_id,))`.
Use inline JSON, opaque IDs and previously accepted `--cause ID` values. Use `--ref REF` for a
candidate. A selection can cite its candidate. A replacement records the new `key` and the outgoing
`replaced` key in the timeline.

A host session whose current requirement has a team or host-led delivery needs a design post in it. Reviewers use
only their review packet, the host only its own events, and other sessions nothing. Their other Kit commands are refused, also
after the delivery has ended. To go on with other work, bind the session to another requirement, or run
`requirement use` or `requirement new` once outside the host session. From another requirement, `requirement list` and the
viewer still name a closed delivery, without its contents. The viewer records no access attempt there and
keeps the trees it already has open. It and `live case list` leave out the live runs of a closed delivery, and
`live case show`, `live case current`, `live case style` and `live run --case` refuse them. A viewer shows everyone with its address what the session that started it may
see, so do not give a designer's viewer to a reviewer. The designer passes the `run_id` from the issue to the host.

- `assign` takes `post`, `previous` (null on first assignment) and a fresh `instance`. `delegate` and
  `reassign` take `task_id` and `post`. In Full, the lead can give a task to a new post before its first
  `assign`. `finish-task` names a live task. The task follows the post across replacement. The run ID,
  allowance and charges persist. End a live call before replacing its instance.
- `call-start` takes `call`, `model`, `started_us` and optional `task_id` and `inputs` (observed input
  digests). `call-end` takes `call`, `ended_us` and `provider_us`, null if unavailable. Teams share four
  slots including reviewers. Use one monotonic time base and order starts by time. Name the active
  `call` on its observations and decisions. Its end must be at or after the latest result it used.
- Link `decision` to issue or observations, `job` to its decision, `observe` to successful receipts,
  then `decision` to those observations. A job has `job`, `kind`, `input_sha256` and optional `revises`.
  Link `candidate` to observations or decisions. An earlier job can still be running at a new decision,
  and a candidate can be selected later. Missing causes are never inferred from adjacent times.

For measured work designate a separate `--host ID --meter host` at issue. This mode requires the
host to bind `DSH_SESSION_ID` on every portfolio operation, including issue and export. A typed
instance name alone conveys no host authority. Before the designer closes, the host supplies a
`boundary` with known scheduler state and no pending work. Use `--meter synthetic` for rehearsals
with an identified mock host. The manual default provides no independent metering.
Only the designated host supplies a `receipt` with `verified` true, `run_id`, `job`, `input_sha256`,
`attempt`, unique `execution`, `started_us`, cumulative `user_us`, `system_us` and `wall_us` and `status`.
A `running` update can include an inner `step`. Only final receipts may publish a result hash.
A `succeeded` result requires `result_sha256`. Use the same monotonic clock for all executions.
An execution may overlap unrelated jobs. Its start must follow or coincide with the end of any
attempt or observed result it depends on.
Charge deltas of user plus system CPU exactly once, including failed, cancelled and external work.
A `cancel` request stays pending until reconciled. One `retry` can cite a `transient` no-result receipt
with `reconciled` true. It needs a new execution. Keep the original job and input. Use
`study budget --delivery DIR/ledger.json` separately from worker estimates.

Host `signal` records have distinct transmission and logical IDs. Mirrored transmissions count once.
Keep public requests, replies with sender, blocks, unblocks, queue changes, automatic continuation and
final output separate. Internal messages carry no text. A `boundary` supplies boolean or null flags
`fatal`, `hard`, `pending`, `authority_ended`, `waiting` and `returned` in precedence order. Waiting
requires a recorded user request. Unknown evidence stays unknown. The first stop freezes selection.
Late receipts still add CPU. `stop_spent` cannot exceed the allowance. `spent_us` keeps any overrun.
If the stop precedes scheduler reconciliation, the host sends `settle` with `{"pending":false}`
once all work and calls have finished. It leaves the first stop and membership intact.
Replay reports exact, bracketed or missing one-percent readings from existing counters.
`interval_counts` summarizes coverage. Each `cpu_intervals` entry identifies the bounding events
and their CPU readings. Only exact matches carry an execution ID or a recorded inner step.

## Optional reviews and independent evaluation

Issue with `--public` containing `brief` and `constraints`. In Full, `invite` names a fresh `instance`,
`review` and `kind`. An optical review can inspect frozen technical history, with
the last report of work that was still running. A mission invitation
also freezes `rules`, `explanations`, `rank` (ordered IDs of all measured receipts) and spend.
During a shared call, request `packet` with `review`, `stage` set to `initial` and `fresh` true. A
host-bound review uses `DSH_OSO_CONTEXT=fresh`. The first mission view contains only the original
public inputs and numeric readings under neutral aliases. Send `judgment` with the same review, stage,
`delivery_sha256`, `verdict` (`accept`, `reject` or `unknown`) and a public `finding`. The first
judgment is immutable. Only then can a mission reviewer request `disclosure` and submit a second
judgment. Packet digests identify delivered material. Late results remain separate. A lead can cite
the judgment in a decision. A run can omit reviews entirely.

Keep the analyst's `ledger.json` and `membership.json` private. Retain the head separately for
`replay --head HASH` to detect suffix loss. Give the evaluator only cleared `prescriptions/` from
closed workspaces. Export neutralizes sequential part labels and strips targets. Attached detectors,
external patterns, coatings and configurations requiring manual reference handling are refused.
Check material text and notices before transfer. Keep task, materials, software, batch, settings and
compensation fixed when deduplicating. Join [independent measurements](imaging-study.md) back to
each cut's own membership. The union only schedules work.

The host must authenticate actors, isolate files and fresh contexts, meter real processes and
screen public evidence. Exclude credentials, private reasoning and unrelated personal data.
A hash chain checks consistency. It cannot authenticate the host. The
[delivery rehearsal](../../scripts/delivery_replay.py) uses synthetic receipts and optical labels
with real Projects. Its optional reference adapter leaves scoring with the external evaluator.

## Rehearse the 20-slot delivery

From a source checkout, set `ENGINE_SHA` to the revision used to build the installed local Engine
wheel. Set `FAREMA_FIG2` to a trusted local copy of the independent `reference/fig2` directory
(the reference option executes its `scoring.py`). Omit `--reference` and the path to run Kit alone.

```sh
python -B scripts/delivery_replay.py --interface process --out run-rehearsal \
  --reference "$FAREMA_FIG2" --engine-revision "$ENGINE_SHA"
os-optics-kit study budget --delivery run-rehearsal/closed/ledger.json
```

The [versioned example](../farema/delivery-v0.3.json) starts with one seed, fills 20 slots, replaces
at capacity, rejects a stale revision, removes and restores one member, then closes with just one
different lens. The private raw receipts account for 700000 of the original 1000000 CPU µs. Expect
1, 20 and 1 members at 0%, 50% and 100%. Under the example's 52/128 gate the reference detects a
robust delivery at half budget and only nominal success at closure with 51 passes. Signed change
from the seed is negative. With `--interface python` the same rehearsal uses the API.

`--example docs/farema/delivery-v0.4.json` runs the [ten-slot example](../farema/delivery-v0.4.json). Its edits are
data, with the names that each cut must keep. The seed is withdrawn first, so the set is known to be empty at 10%
(`keys: []`), while a cut that the reading has not passed stays unknown (`keys: null`). At capacity an eleventh design
is refused and a replacement is accepted. The seed is removed and restored, and the design held at 50% is replaced
later. It counts at 50% only. The run closes at 70% and its last ten designs stand at 100%.
Only the synthetic labels drive these reference outcomes. No optical qualification is implied.

## Check child CPU and cancellation on POSIX

```sh
python -B scripts/delivery_meter_probe.py --out run-meter --engine-revision "$ENGINE_SHA"
os-optics-kit study budget --delivery run-meter/closed/ledger.json
```

The standalone [meter probe](../../scripts/delivery_meter_probe.py) starts two Engine processes
in sequence and measures each change in child user and system time with `RUSAGE_CHILDREN`. Keep
other children out of this process. The first returns an effective focal length near 22.27486 mm.
The second reaches a checkpoint after calculation. A simulated host records a blocked request
while that child is still alive and returns a neutral reply. The probe cancels the child before
publication and charges both executions. Expect one request, no human reply, a denied reviewer
write and the same balance after lead replacement. The ledger labels the host `synthetic`.
These measurements cover only the two local children.

## Explicit assignments and execution costs

Pass an inline JSON object to `node portfolio init --assignment` or a dict to `Portfolio.init(assignment=...)`.
Omitting it keeps the arm presets. For example, this fixed team uses `--arm B1`.

```json
{"schema":"os-optics.assignment.v1","roster":"fixed","execution":"posts","reviews":["optical","mission"],"secretary":true}
```

A `single` roster needs B0, `owner` execution, no reviews and no secretary. With `fixed` (B1) and
`flexible` (Full), assign an `executor` and delegate it a task. Only a flexible team can add posts or
move tasks. Each post needs its live `task_id` to dispatch work. With `posts` execution, the lead
inspects evidence, selects existing nodes and closes. With `owner` it can also run jobs.
Choose either review, both or neither. The optional `secretary` can submit `record` events with
`kind` (`brief`, `decisions` or `open_items`) and `sha256` of the saved record. It cannot execute jobs.
If process controls are set, they must agree. Keep host reminders off. The host must still bind sessions
and restrict shell, script, file and direct Engine access. The ledger checks the operations it receives.
Compare `assignment` with `capabilities` and inspect accepted and refused events in the replay.

An optional `job.attribution` object names the initiating `action` ID, `origin` (`team`, `host` or
`automatic`) and `operation` (`nominal`, `search`, `edit`, `dfx`, `tolerance-sampling`, `tolerance-evaluation`,
`report`, `mixed` or `other`). Add `design_sha256` of the actual input and `parent_job` when known.
A parent link identifies a separately charged job. Workers already inside a charge never submit another
receipt. A final receipt may give `exclusive_us`, a map of individual operations to disjoint CPU shares.
Use `mixed` for unresolved splits. A single known operation takes the final charge unless shares are explicit.
A successful receipt may include `evidence` with `evaluated` (all outcomes), `passed`, `unknown` and optional
`sample_set_sha256` and `conditions_sha256`. These are observations and carry no acceptance rule.

With an assignment or annotated work, replay returns `attribution` with one row per execution, including
cancelled and retried work. Sum only `inclusive_us` for total spend. Each row splits that charge into
`exclusive_us` and `unattributed_us`. A live row has no end time. Missing observations stay unknown.
