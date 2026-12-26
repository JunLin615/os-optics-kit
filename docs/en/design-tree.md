# Design tree

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/design-tree.md)

`os-optics-kit node` records designs in a design tree that lives in the workspace. Each requirement (what is to be
designed) owns one tree, under `.os-optics/designs/<id>/`. A node holds one Project, its parent nodes, what changed
from the first parent, the metrics of a run of it with their provenance, the Engine and catalog it was evaluated
with, and archived files such as the run evidence. A solution is a named line of nodes (`s1`, `asphere`, ...): one
way of answering the requirement. A milestone is a node marked as worth a person's attention.
[How work is organised](requirements-and-solutions.md) introduces these words; this page is the reference of the
command. Every command is one process that reads and writes files: a coding agent, a script or a person can record
a baseline, start solutions, compare them and check one out later from a new process, with no viewer or server
running.

## Install and entry points

`python -m pip install os-optics-kit` installs the command. `commit` and `checkout` load and hash Projects with the
Engine `os-optics` (installed with the kit); `node --help` and the `--help` of every subcommand do not import it.

```text
os-optics-kit node commit P.json [--branch SOLUTION] [--parent REF|HEAD|none]... [-m MSG]
    [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID] [--no-mark] [--mark delivery]
    [--prescription FILE [--physical-parent SHA256]... [--architecture LABEL]]
os-optics-kit node lineage
os-optics-kit node status [--solution NAME]
os-optics-kit node solution start NAME [--from REF|requirement] [--title T]
os-optics-kit node solution list [--workspace DIR]
os-optics-kit node solution status NAME active|abandoned|chosen [--reason TEXT]
os-optics-kit node solution title NAME TITLE [--workspace DIR]
os-optics-kit node mark REF milestone|delivery [-m MSG]
os-optics-kit node unmark REF milestone|delivery [--workspace DIR]
os-optics-kit node verify [REF] [--solution NAME] [--no-engine] [--all-nodes] [--repair]
os-optics-kit node reproduce REF [--keep DIR]
os-optics-kit node log [REF] [--all] [--graph] [--limit N]
os-optics-kit node show REF [--project]
os-optics-kit node diff A B [--metrics-only]
os-optics-kit node checkout REF --out P.json [--overwrite]
os-optics-kit node ref BRANCH NODE [--expect OLD]
os-optics-kit node gc [--dry-run] [--grace 1h]
os-optics-kit node layout docked|floating|minimized [--reason TEXT]
os-optics-kit node schema tree|node|event|artifact [--workspace DIR]
```

Every command takes `--workspace DIR` and `--requirement ID|none`. `--solution` is another spelling of `commit
--branch`: a solution and its branch are one thing.

### Which tree a command uses

The workspace is the directory that holds `.os-optics/`. `--workspace DIR` names it; without it, the nearest of the
current directory and its parents that holds `.os-optics/current.json`, `.os-optics/VERSION` or
`.os-optics/designs/` is used, else the current directory. In that workspace a command uses, in this order:

1. the requirement a host bound the process to (the OS Optics app binds every conversation to one), in the host's
   workspace;
2. `--requirement ID`, or with `--requirement none` the workspace-wide tree `.os-optics/` that kits before
   requirements wrote;
3. the workspace's current requirement, named in `.os-optics/current.json`
   ([working outside the app](requirements-and-solutions.md#working-outside-the-app));
4. the workspace-wide tree, when it holds at least one node: a workspace of an earlier kit keeps working as it
   did, and nothing is moved.

With none of these, `commit` and `solution start` start a requirement (named after the Project or the workspace
folder, with an empty statement), make it current and report it as `requirement_created`; every other command
except `schema` and `layout` refuses with `TREE_NOT_FOUND`. A workspace that has requirements but no current one
answers `TREE_NOT_FOUND` too, with the list of its requirements: choose one with `os-optics-kit requirement use
ID`. Inside a host, a `--requirement` other than the bound one is refused with `REQUIREMENT_HOST_OWNED`.

A host binds a conversation to one solution as well as to one requirement. In such a process a commit without
`--branch` writes that solution, and `HEAD`, the default reference of `node log`, `node show` and `node diff`, and
`--parent HEAD` mean that solution's own line: its newest node, or, before its first node, the node it starts
from. A solution that starts from the requirement and has no node yet has an empty log. Choosing another
requirement or solution is done with the host's own tool, not with these commands (see
[Conversations](requirements-and-solutions.md#conversations)).

Every command prints one compact JSON document on stdout (`"status": "COMPLETED"`) and exits 0; a refusal prints
`{"error": {"code", "message", ...}}` on stderr and exits 4 (`BAD_ARGUMENT` for options the command does not
take). `node show --project` prints the Project itself and `node schema X` the JSON Schema.

## Layout

A tree root is `.os-optics/designs/<id>/` for a requirement and `.os-optics/` itself for the workspace-wide tree
of earlier kits. Both have the same layout:

```text
<tree root>/
  design.json                     the requirement's registration: name, statement, earlier statements
                                  (a requirement's tree only)
  VERSION                         {"schema":"os-optics-kit.tree","schema_version":1}
  lock                            byte-lock file (content irrelevant)
  objects/ab/<project_hash>.json  canonical Project bytes; ab = the first two hex digits
  nodes/<node_id>.json            immutable node document
  refs/heads/<solution>           node ID plus a newline: the solution's newest node
  refs/HEAD                       "ref: refs/heads/<solution>" (symbolic) or a node ID (detached)
  solutions/<name>.json           one immutable record per solution: title, where it starts, who started it
  marks.jsonl                     appended marks: a solution's status and title, a node's milestone and delivery
  provenance.jsonl                who committed each node, one line per commit
  artifacts/cd/<sha256>.<ext>     archived bytes (run evidence, resources, your own files)
  events.jsonl                    the current event segment
  events/<first_seq>.jsonl        rotated event segments (20-digit first sequence number)
  tmp/                            staging on the same volume; tmp/intent.json is a pending ref update

.os-optics/current.json           the workspace's current requirement and solution, for use outside a host
```

Folder and file names keep the word "design" (`designs/`, `design.json`, ids `d-...`), so existing workspaces need
no conversion. A new tree has no `refs/HEAD` until its first solution gets its first node; from then on `HEAD`
names an existing solution.

Objects, nodes and artifacts are immutable and named by their content: the object by the Project's Engine hash
(`osc1`, `ProjectDocumentV2.content_hash()`), an artifact by the SHA-256 of its bytes, a node by the SHA-256 of
its `identity` block. The object is the canonical form a run writes as `RUN/project.json` (sorted keys, indented,
final newline). Every read validates what it reads; a file whose bytes no longer match its name is refused with
`TREE_OBJECT_CORRUPT`, a file a node references that is gone with `TREE_OBJECT_MISSING`.

A node (`os-optics-kit.tree.node`, version 1) has the members `schema`, `schema_version`, `node_id`, `identity` and
`recorded`. `identity` holds `parents`, `project` (`hash`, `sha256`, `size`), `edit` (`message`, `base`, and
`changes`: one RFC 6901 `pointer` and readable `path` per changed field), `metrics`, `engine` (`version`,
`build_id`), `catalog` (`pinned_version`, `active_version`, `active_sha256`), `artifacts` and `resources`.
`recorded` (time, host, process, kit version) is outside the hashed identity, so the same commit made twice, on
any machine with the same Engine build and catalog, gives the same `node_id`.

A solution and its branch are one thing: the branch `refs/heads/<name>` points at the solution's newest node.
Solution names are lowercase so that two names never collide on a case-insensitive disk: `[a-z0-9][a-z0-9._-]*`,
at most 63 characters, no `..`, not ending in `.`, `.lock` or `.tmp`, not a Windows device name (`con`, `nul`,
`com1`, ...), not `head` and not 64 hex digits. Anything else is refused with `BRANCH_NAME_INVALID`.

## Worked example: a baseline and two solutions

Record a baseline with the metrics of its run and a note:

```bash
os-optics project run baseline.json --out-dir run-baseline
os-optics-kit node commit baseline.json -m "baseline" --run run-baseline --artifact note=notes.md
```

```json
{"status": "COMPLETED", "node_id": "5f0c...", "created": true, "ref_updated": true, "branch": "s1",
 "solution": "s1", "label": "s1·1", "milestone": true, "marks": ["milestone"], "old": null, "parents": [],
 "project_hash": "8a41...", "changes": 0, "metrics": 3, "artifacts": 4, "resources": 0, "seq": 1,
 "requirement": "d-66dcbdce1ad4",
 "requirement_created": {"id": "d-66dcbdce1ad4", "name": "baseline", "created": true}, "workspace": "..."}
```

In a workspace with no record yet, the first commit starts a requirement and its first solution. The solution is
named by `--branch`, else `s1`, and `refs/HEAD` names it. `label` is the node's solution and its position in it
(`s1·1`: the first node of `s1`). A node committed with this command is a milestone. Without `--parent`, a commit's
parent is the newest node of its solution; `--parent none` makes a root. Give the requirement its name and
statement with `os-optics-kit requirement set --name NAME --statement TEXT`.

Edit one radius in a copy, run it and commit it on `s1`; then start two solutions from that node:

```bash
os-optics project run radius.json --out-dir run-radius
os-optics-kit node commit radius.json --branch s1 -m "L1 S1 radius 51.5 mm" --run run-radius
os-optics-kit node solution start cand-a --from s1 --title "Biconvex L1"
os-optics project run cand-a.json --out-dir run-a
os-optics-kit node commit cand-a.json --branch cand-a -m "biconvex L1" --run run-a
os-optics-kit node solution start cand-b --from s1 --title "LCOS blaze"
os-optics project run cand-b.json --out-dir run-b
os-optics-kit node commit cand-b.json --branch cand-b -m "LCOS blaze" --run run-b
```

`solution start` registers the solution and says where it starts; its first commit continues from that node.
Outside a host the started solution also becomes the workspace's current one (`"current": true`), so a following
commit without `--branch` writes it; in the workspace-wide tree of an earlier kit, which has no `current.json`,
`HEAD` is pointed at it instead. Inside a host the conversation stays on the solution it is bound to: the answer
has `"current": false`, `bound` (that solution) and `next`, which says so and names the host's `requirement` tool
(action `solution`), which starts a solution and moves the conversation to it. `next` also appears outside a host
when the started solution is not where the next commit goes (a requirement that is not the current one), with the
`node commit ... --branch NAME` that writes it.

A radius edit is one field: `changes` of the second node holds exactly one pointer, such as
`/optical_models/0/model/surfaces/0/radius_mm`. Repeating a commit with the same Project, metrics, artifacts and
message returns the same `node_id` with `"created": false` and writes nothing. It still takes the workspace lock
once, so a commit of that node that was interrupted after its ref write is completed (its event appended, reported
in `recovered`) before the repeat reports success.

Inspect and compare:

```bash
os-optics-kit node log --all --graph --limit 50
os-optics-kit node show cand-a
os-optics-kit node diff cand-a cand-b
os-optics-kit node diff s1 cand-a --metrics-only
```

`log` lists the nodes reachable from `REF` (default `HEAD`; `--all`: from every branch), children before parents,
each with `node_id`, `label`, `parents`, `project_hash`, `message`, `t`, `refs`, `milestone`, `marks`, `auto`
(true when only the kit's own commits of finished runs and studies recorded it), `kind` (`run` or `study` for
such a node, else null) and its number of metrics. `--limit N` lists at most the N newest; `truncated` then says
how many more there are. Every finished run is a node, so give `--limit` on a tree that is used. `--graph` adds
`edges` (`[child, parent]`; with `--limit`, those between the nodes listed), the branch heads and `HEAD`. `show` prints the node, the refs that point at it and a
`verification` block: it re-hashes the object, every artifact and every resource and reports each, so a damaged
blob is visible without a failure; its `metrics` entry (`ok`, `problems`) checks, without the Engine, that the
metrics belong to the node: the provenance names the node's Project, the archived run record states that Project
and the provenance's Engine input and result hashes, and the archived manifest lists the archived record and result
by their SHA-256 (for a metrics file: the archived file states the node's Project). `diff A B` gives the Project changes with their values (`project.changes`:
`pointer`, `path`, `before`, `after`), the metrics side by side and the artifacts added and removed.

A reference (`REF`, `A`, `B`, `NODE`) is `HEAD`, a solution name (its newest node), a node ID, or a unique prefix
of at least 6 hex digits (`REF_AMBIGUOUS` lists the candidates), optionally followed by `~N` for the N-th first
parent (`s1~2`). A solution name wins over a prefix. A solution that was started but has no node yet is not a
reference (`REF_NOT_FOUND`), and neither is a label such as `s1·3`: a label is for people to read and to cite. In a
command, give the node ID (`node status` and every commit print it beside the label), or count back from the
solution's newest node with `~N`.

Check a candidate out from a new process, then run it:

```bash
os-optics-kit node checkout cand-a --out picked/project.json
os-optics project run picked/project.json --out-dir run-picked
```

`checkout` verifies the node, its object (SHA-256 and Engine hash) and every archived artifact, writes the Project
to `--out` and its resources beside it, and moves `HEAD`: to the solution when `REF` is a solution name (or
`HEAD`), else to the node ID (detached). Outside a host, checking out a solution also makes it the workspace's
current solution. An existing `--out` with other bytes is refused (`OUTPUT_EXISTS`) unless
`--overwrite`; identical bytes are fine. Checkout never needs the original run directory: the evidence is in the
tree. Its output names `node_id`, `project_hash`, `out`, `resources` and how many evidence files it verified.

`node ref BRANCH NODE` creates or moves a branch; `--expect OLD` makes it a compare-and-swap (`--expect none`: the
branch must not exist yet). `commit --expect-head ID` does the same for the branch a commit moves. When another
process moved the branch in between, the command refuses with `REF_CHANGED` (`expected`, `actual`) and writes
nothing; read the new head and decide again. A commit without `--parent` expects the branch where it read it, so
two processes that commit to one solution never overwrite each other: one of them gets `REF_CHANGED`. Two
processes that each make the first commit of a new solution they name with `--branch` both succeed: the second
takes the next free name (`cand-a-2`, ...) and reports it as `solution`, with the name it asked for as
`renamed_from`. That is the only case of a rename. A commit with `--expect-head`, a commit to the solution a host
bound the process to, a commit without `--branch` (to the default solution) and the kit's own commit of a finished
run get `REF_CHANGED` instead and are not renamed: their retry continues the solution.

Two members of a commit's result say where its node stands. `forked_from` (`{"node", "solution"}`) appears when
the first commit of a solution that has no record and no `--parent` continued from the node `HEAD` names.
`shared_with` appears when the node was first committed on another solution (the same state committed to a second
one): the label then names that first solution.

## Solutions

A solution is a named line of nodes with a small record of its own, `solutions/<name>.json`: its title, the node
it starts from (none: it starts from the requirement, so its first node is a root), who started it and when. The
record is never rewritten.

```bash
os-optics-kit node solution start asphere --from s1 --title "Custom asphere"
os-optics-kit node solution list
os-optics-kit node solution status s1 abandoned --reason "length floor reached"
os-optics-kit node solution status asphere chosen
os-optics-kit node solution title asphere "Custom asphere, 2 elements"
```

- `solution start NAME [--from REF|requirement] [--title T]` registers the solution; its branch appears with its
  first commit. The output is `{"solution", "requested", "renamed", "from", "title", "requirement", "current"}`.
  A name that is taken gets a suffix (`asphere-2`, `asphere-3`, ...) instead of a refusal: `solution` is the name
  to use and `renamed` is true. Two workers that start a solution under one name at the same moment each get their
  own.
- A commit to a name that has no record registers the solution by itself, so nobody is refused for skipping
  `solution start`. Without `--parent` such a commit continues from the node `HEAD` names.
- `solution status NAME active|abandoned|chosen` records the status. `abandoned` needs `--reason` and keeps every
  node. At most one solution is chosen: choosing another returns the earlier one to `active`.
- `solution title NAME TITLE` gives a solution a new title. `solution list` prints every solution, oldest first,
  with `status`, `reason`, `from`, `head`, `nodes` and `registered`.

A tree written by an earlier kit has no solution records. Its solutions are read from what it has: every branch,
and every branch its commit events or provenance lines name, `main` included. A node belongs to the solution of
its first commit. Nothing is written back until something commits to them.

## Milestones and marks

Marks are lines appended to `marks.jsonl` beside the tree. A node is never rewritten to carry one.

```bash
os-optics-kit node mark asphere delivery -m "delivered"
os-optics-kit node mark 3f9a2c milestone -m "meets the spot target"
os-optics-kit node unmark 3f9a2c milestone
```

- `milestone`: worth a person's attention. A node made by `node commit` is a milestone unless `--no-mark` is given.
  A node the kit records by itself for a finished run or study is not one until it is marked. Every node of a tree
  written by an earlier kit is a milestone.
- `delivery`: what was delivered. `node commit --mark delivery` sets it with the commit. Both answer
  `criteria_changes` (next section).
- `unmark` withdraws a mark. The earlier line stays in the file; the newest line of a mark wins. `gc` keeps every
  milestone, also one whose solution was moved back past it; `node unmark REF milestone` releases it.
- What a milestone says (its `message` in `node status`, its note in the tree panel) is the words of the newest
  mark it carries that has words, by the mark's time, else the node's commit message.

### What changed in the criteria

Setting the `delivery` mark compares what the delivered node is judged by with what the requirement was first judged by.
The tree already holds the answer: every node keeps its run's metrics with their bounds, its Project keeps the targets,
and its message says why it was made. For example, a waist radius within 1 % was missed, and a beam radius within 2 %
took its place:

```json
"criteria_changes": {
  "targets": [{
    "id": "waist", "change": "absent",
    "criterion": {"metric": "waist_radius_x_mm", "observation_id": "collimated", "target_value": 1.0,
                  "tolerance_rel": 0.01, "unit": "mm", "plane": {"...": "..."}},
    "nodes": [{"node_id": "...", "label": "s1·2", "message": "judge the radius on the plane",
               "added": [{"id": "expanded_radius", "metric": "beam_radius_mm", "tolerance_rel": 0.02, "...": "..."}]}],
    "original_result": {"value": 1.5, "unit": "mm", "status": "FAIL", "node_id": "...", "label": "s1·1"}}],
  "conditions": [], "planes": []}
```

| Field | Meaning |
| --- | --- |
| `targets[].change` | `changed`: the criterion reads otherwise, `changes` lists `path`, `before` and `after` (bounds, metric, plane, the plane's aperture). `absent`: the delivered design does not state it any more, or a metric of a metrics file was not evaluated for it; `criterion` is the original |
| `targets[].nodes` | the nodes on the delivered node's line where that happened, with their messages. `message` null: only a run recorded the node, so no reason is on record. `added`: the criteria that came in the step that dropped this one |
| `targets[].original_result` | the result under the original criterion: the delivered value against the original bounds when both measure the same thing, else the newest node that was evaluated under the original. A value that is not exact is `UNKNOWN` |
| `conditions` | changes of the system aperture and the sources since the first evaluation |
| `planes` | moved planes of targets that both designs state |
| `unread` | how many nodes could not be read; only when there are any |
| `studies` | only when the requirement's history holds a [tolerance study](studies.md#tolerance-studies-with-compensation) node: how the newest one on the delivered node's line judges otherwise than the first (next table) |

A criterion counts from the first node that evaluated it, in any solution of the requirement, up to the delivered node.
Tightened criteria are listed like loosened ones. Targets named `assumed_...` that only steered a search, and targets added
to the ones there were, are not listed. From Python: `tree.mark(REF, "delivery")["criteria_changes"]`.

A tolerance study judges a design by more than its targets: its yield goal (`yield_goal` in the spec), the
compensation it solves, and its method (the perturbed parameters with their distributions, the samples, the selected
targets, the generator, the value use, physical groups). Its node archives the study's `summary.json`, so these are
compared too, with what the samples were judged by in the studied Project: the selected targets as it states them
(`method.acceptance`, so a bound loosened before a later study is listed, for example
`method.acceptance.spot_radius.maximum`) and the system aperture and sources (`method.conditions`). The seed is not
compared: another seed draws other samples of the same distributions. A goal without a `stage` is the `as_built` one.
For example, a goal of 95 % that became 85 %:

```json
"studies": [{
  "id": "tolerance", "change": "changed",
  "changes": [{"path": "yield_goal.pass_fraction", "before": 0.95, "after": 0.85}],
  "nodes": [{"node_id": "...", "label": "s1·3", "message": "95 % is out of reach without a focus adjustment"}],
  "study": {"node_id": "...", "label": "s1·3", "message": "...", "same_project": true},
  "original_result": {"node_id": "...", "label": "s1·3", "same_project": true, "samples": 20, "yields": {"as_built": {
    "passes": 18, "samples": 20, "fraction": 0.9, "wilson_95": {"low": 0.699, "high": 0.972}, "status": "UNKNOWN"}}}}]
```

| Field | Meaning |
| --- | --- |
| `studies[].change` | `changed`: `changes` lists `path` (under `yield_goal`, `compensation` or `method`), `before` and `after`; `absent`: the delivered node's line has no tolerance study, `criterion` is the first one's |
| `studies[].study` | the newest study on the line, and whether it studied the delivered Project (`same_project`) |
| `studies[].nodes` | the study nodes on the line where the criteria changed, with their messages |
| `studies[].original_result` | the yield of a study with the original compensation and method, its acceptance and conditions included, but any sample count (`samples`): of those, a study of the delivered Project first, then one on the delivered line, then the one with the most samples, the newest among equals (at least the first study itself), per stage: `as_built` (PASS of all requested samples) or `compensated` (the compensated outcome of a solved sample, the as-built one of any other; a locked-focus study's joint decisions), for the stage of the original goal, both without one. With a goal, `status` is `PASS` when the Wilson 95 % interval lies at or above it, `FAIL` when below, else `UNKNOWN`. A study run with `--zero-tolerance` has no yield (`reason`) |
| `studies_unread` | study results that could not be read (a missing or corrupt file), only beside a readable tolerance study; a history without one answers as if it had no study results (`node verify` reports the file) |

## Finished runs become nodes

A run that finishes with a result and belongs to a requirement is committed to its solution by the kit itself:
its parent is the solution's newest node, the run's evidence is archived, and no milestone mark is set. The
provenance line of such a commit carries `"auto": true` and `"kind": "run"`.

- **Which runs.** Runs that go through the kit: `os-optics-kit live run`, the `os-optics` command of a product
  that feeds its runs to the Live page (the OS Optics app does; `OS_OPTICS_KIT_LIVE_AUTO`), and, in such a product,
  `edit --run` (it prints no node line: its node is the solution's `last` in `node status`). A
  run started with the Engine's own `os-optics` command outside such a product knows nothing of the tree: record
  it with `node commit P.json --run RUN_DIR`.
- **Which requirement.** Inside a host: the requirement and solution the process is bound to, and only for a run
  of a Project inside the bound workspace, written inside the conversation's own working folder. A run of a
  Project outside the bound workspace (one of the kit's library cases, a file of another place) is no node, also
  when its `--out` lies inside the workspace; it is shown on the Live page as before. Outside a host: the current
  requirement of the workspace the Project file lies in (the nearest folder from the Project's own upward that
  holds `.os-optics/current.json`, `.os-optics/VERSION` or `.os-optics/designs/`) and its current solution. The
  directory the command is started in does not matter. A Project in no workspace, in a workspace with no current requirement, or in a workspace
  that only has the workspace-wide tree of an earlier kit is not recorded by itself.
- **Which results.** The run ended with exit status 0 to 3 and the execution outcome `COMPLETED` or `PARTIAL`, and
  its run directory holds the run of the Project content it started with. Targets that are not met do not prevent
  a node. A failed, cancelled or stale run is not committed. A run of a Project with configurations (a zoom
  Project), and of a Project that names a file the tree cannot archive, is not recorded either: no node line, no
  warning, and one reason on the attempt's end record, `node_skipped` (`{"reason": "CONFIGURATIONS" |
  "RESOURCE_UNSUPPORTED", "message"}`). The end record of a run that became a node names it (`node_id`); for a
  run started before its requirement had a solution it also names the `solution` the node went to, so the Live
  page shows the run under it.
- **The node line.** The run names its node in one line on stderr, after the run's own output:
  `{"node": {"node_id", "label", "solution", "requirement", "created"}}`. `live run` and the product's `os-optics`
  print the same line, and stdout stays exactly what the Engine printed. `created` is false when the solution's
  newest node already records this content: the run returns that node and adds nothing.
- **A commit that fails never fails the run.** The exit status stands. `live run` prints
  `{"warning": {"code": "NODE_NOT_RECORDED", "message", "reason"}}` on stderr: `reason` is the refusal's code
  (`INTERRUPTED` for Ctrl-C after the run finished) and
  `message` ends with the command that records the run by hand, with its real paths: `os-optics-kit node commit
  <Project> --run <run>` (for a study `--artifact study.result=<summary>`), outside a host `--workspace W
  --requirement ID --branch S` naming where the run belonged, and `--no-mark`, since an automatic node is no
  milestone. The attempt's end record keeps the same warning as `node_warning`. The product's `os-optics` prints
  only what the Engine prints, so there the missing node line is the sign: `node commit P.json --run RUN_DIR
  --no-mark` records the run.

A study (`sweep`, `sensitivity`, `tolerance`, `zoom`, `optimize`, `study run`) is one node when it finishes, under
the same two rules for the requirement. The node holds the study's Project with the study's result summary
archived under the role `study.result`, and its provenance line says `"kind": "study"`:

| Study | Project of the node | Archived summary |
| --- | --- | --- |
| `sweep`, `sensitivity`, `tolerance`, `study run` | the base Project the study analysed | `STUDY_DIR/summary.json` |
| `zoom` | the Project it wrote, `OUT/project.json` | `OUT/trajectory.json` |
| `optimize` | the best Project, `OUT/best-project.json` (no feasible design: the base Project) | `OUT/result.json` |

The command's JSON document on stdout gains `node`, with the five members of the node line. A study's node has no
metrics of its own, because no single run stands behind it. Its samples are never nodes; the study's folder is
their record. A summary larger than 2 MiB is archived without its long lists (`lists_left_out` gives their
lengths). A planned, cancelled or interrupted study records nothing, and neither does a study of a Project that is
no file. A `sweep`, `sensitivity` or `tolerance` study (also one `study run` executed) finds its base Project by
the path its `study.json` names (`base_project.file`, as given when it was planned): as given from the current
folder, then beside the study,
then in each of up to 8 folders above the study's, and takes the first that holds the very Project the study
analysed (by its digest). A study whose base Project was edited meanwhile records nothing and says so with the
`NODE_NOT_RECORDED` warning, `reason` `BASE_PROJECT_CHANGED`; one whose base Project is found nowhere warns with
`reason` `BASE_PROJECT_NOT_FOUND` and the `node commit ... --artifact study.result=<summary> --no-mark` that
records it on the study's requirement wherever it is run (outside a host it names the study's `--workspace`,
`--requirement` and, when it has one, `--branch`). A commit that fails prints the `NODE_NOT_RECORDED` warning on stderr and leaves the study's result and
exit status as they are. `optimize --commit-best` commits the run of the best Project on purpose; that
node is the study's node, and no second one is made.

When somebody commits on purpose a state that a run already recorded, and that node is still the solution's
newest, the commit takes the node over instead of recording the state twice: it returns that node with
`"adopted": true` and keeps its message on the node's milestone mark. When other nodes have followed it, the
commit makes a new node on top of them. A node that was committed on purpose is never taken over.

## The state of a requirement: `node status`

`node status [--solution NAME]` prints one document whose size is bounded however large the tree is. A worker
reads it instead of walking the log.

```json
{"status": "COMPLETED",
 "requirement": {"id": "d-66dcbdce1ad4", "name": "780 nm 2x beam expander", "statement": "...",
                 "created_at": "...", "updated_at": "..."},
 "solutions": [
  {"name": "s1", "title": null, "status": "abandoned", "reason": "length floor reached", "from": null,
   "head": "5a1e...", "nodes": 1, "registered": true, "milestone_count": 1,
   "milestones": [{"node_id": "5a1e...", "label": "s1·1", "message": "baseline", "t": "...",
                   "marks": ["milestone"]}],
   "last": {"node_id": "5a1e...", "label": "s1·1", "t": "...", "message": "baseline"},
   "metrics": {"node_id": "5a1e...", "label": "s1·1", "scanned": 1, "items": [
     {"id": "expanded_waist", "metric": "waist_radius_x_mm", "unit": "mm", "value": 1.996, "value_kind": "EXACT",
      "status": "PASS", "better": "margin", "margin": 0.0199,
      "best": {"node_id": "5a1e...", "label": "s1·1", "value": 1.996, "margin": 0.0199}}]},
   "conversations": [], "running": []},
  {"name": "asphere", "title": "Custom asphere", "status": "chosen", "reason": null,
   "from": {"node": "5a1e...", "solution": "s1"}, "head": "ed59...", "nodes": 1, "...": "..."}],
 "chosen": "asphere", "current": "asphere", "unassigned": {"nodes": 0},
 "counts": {"nodes": 2, "solutions": 2, "milestones": 2}, "truncated": false, "workspace": "..."}
```

- `requirement` is null for the workspace-wide tree. `current` is the solution a commit without `--branch`
  writes.
- Of each solution: where it starts (`from`), its newest node (`head`, `last`), its `nodes`, the exact
  `milestone_count`, and the newest 20 `milestones` (nodes with a delivery mark included). At most 200 solutions
  are listed; `truncated` says when something was left out.
- `running` lists the solution's runs in progress, newest first, at most 20: `{"case", "attempt",
  "started_at"}` with `conversation` and `activity` (the command of an analysis) when they are known. A run
  that has ended, or whose process is gone, is not listed.
- `metrics.items` holds each target at the solution's newest node that has metrics. `best` names the node with the
  best value, and is given only where the stored metric states which direction is better (`better`: `lower`,
  `higher`) or carries a pass margin (`margin`). No direction is guessed. The document reads a bounded number of
  nodes for metrics, the most recently active solutions first; a solution it had no reads left for carries
  `"metrics_skipped": true`: `node status --solution NAME` gives its metrics.
- The line of a solution is its branch's node and that node's ancestors. A node first committed on the solution
  that is no longer on its line (the branch was moved back past it with `node ref` or `node commit --parent`) is
  still counted in `nodes` and listed among the milestones with `"off_line": true`, but it is never `last` and its
  metrics are not the solution's; the solution's entry then carries `"off_line": N`, how many there are. A
  solution whose branch names a node of another solution and that has no node of its own on its line (after
  `node ref`, or a first commit of a state another solution already recorded) has that node as `last` and carries
  `"shared_with": <that solution>`.
- `unassigned` counts nodes that belong to no solution, such as nodes left by a refused commit.

## Verify and reproduce

`node verify` checks the record against itself and changes nothing (except with `--repair`, below):

```bash
os-optics-kit node verify
os-optics-kit node verify asphere~1 --no-engine
os-optics-kit node verify --solution asphere
```

Without an argument it checks the whole tree: every stored node (its Project, every artifact and resource
against their hashes, the binding of its metrics to its archived evidence, every parent present), every branch
and `HEAD`, every solution record (valid, and the node it starts from stored) and every mark (naming a stored
node or an existing solution). `REF` checks one node, `--solution NAME` one solution. `--no-engine` skips
re-reading each Project with the Engine; `--all-nodes` lists every node checked, not only those with a problem.

```json
{"status": "COMPLETED", "ok": true, "scope": "tree", "checked": 12, "failed": 0, "failures": {}, "nodes": [],
 "nodes_truncated": false, "refs": {"ok": true, "problems": []}, "solutions": {"ok": true, "problems": []},
 "marks": {"ok": true, "problems": []}, "requirement": "d-66dcbdce1ad4", "workspace": "..."}
```

`verify` reports what it finds instead of refusing: with a problem, `ok` is false and the exit code is 1. Its
size is bounded: `nodes` lists only the nodes that failed, at most 50 (`nodes_truncated` true when there are
more; `--all-nodes` lists every node checked). `checked` and `failed` stay exact, and `failures` counts the
failing nodes by the first check each fails (`{"TREE_OBJECT_MISSING": 1200}`), so a problem every node has reads as
one line. The problems of `refs`, `solutions` and `marks` carry a `code`:

| Code | Where | It means |
| --- | --- | --- |
| `TREE_OBJECT_MISSING` | `refs` | a branch or `HEAD` names a node that is not stored |
| `TREE_OBJECT_CORRUPT` | `refs` | a branch file or `HEAD` cannot be read; the `message` names the `--repair` command |
| `HEAD_DANGLING` | `refs` | `HEAD` names a solution that has no node; the next commit settles it |
| `HEAD_MISSING` | `refs` | the tree has branches and no `HEAD`; the next commit writes it |
| `SOLUTION_BRANCH_MISSING` | `refs` | a solution has stored nodes and no branch file; the `message` names the `node ref NAME NODE` that restores it at its newest node (until then a commit to it is refused with the same code) |
| `SOLUTION_RECORD_INVALID` | `solutions` | a solution record cannot be read; the solution still reads from its commits |
| `SOLUTION_FROM_MISSING` | `solutions` | the node a solution record starts from is not stored |
| `MARK_NODE_MISSING`, `MARK_SOLUTION_MISSING` | `marks` | a mark names a node or a solution the tree does not have |

`refs` and `solutions` may also carry `notes`: facts that are no damage and leave `ok` alone. `HEAD_UNBORN`: `HEAD`
names the `main` an earlier kit wrote when it made the tree and nobody committed to. `SOLUTION_FROM_MISMATCH`: a
solution's record starts from another node than its first node's parent (its first commit named another
`--parent`); `node status` and the Viewer follow the node.

### Repair after a power loss

`VERSION` and the files under `refs/` are written durably, like nodes. A disk that does not keep that promise can still
leave one empty or full of NUL bytes when the power fails. Every command is then refused with `TREE_OBJECT_CORRUPT`,
and the message names the command that helps:

```bash
os-optics-kit node verify --repair
```

It writes the damaged file again when the records leave one possible content, keeps the damaged file beside it as
`<name>~damaged`, and then verifies the whole tree. The result carries `repair`:

- `restored`: the files written again (`path`, `value`, `kept`). `VERSION` has one possible content. A branch gets the
  node its last event names.
- `undecided`: what the records do not settle. For a branch, the `message` says why, `candidates` lists the possible
  nodes and nothing is written. Compare them with `node show` and choose with the `node ref NAME NODE` the message
  gives. This happens when a change was interrupted (the branch held the node before or after it), when a stored
  node that no event names may be newer, or when the journal itself is damaged. A `HEAD` that cannot be told is moved
  aside: the tree then has none, and the next commit that names its solution writes it.

A `VERSION` that states another schema version is never replaced. No node, artifact or recorded event is changed.
While the branch of an interrupted change is damaged, writing commands are refused, so the evidence stays. The same
holds for any damaged file under `refs/` while the journal's last line is cut off. Several branches may be undecided at
once: choose every one of them before you run the repair again.

`node reproduce REF [--keep DIR]` answers a different question: does the design still give the recorded numbers?

```bash
os-optics-kit node reproduce asphere
os-optics-kit node reproduce 3f9a2c --keep check-3f9a2c
```

It checks the node out to a private folder, runs the Engine on it and compares the target metrics of the new run
with the recorded ones. It writes nothing to the tree. `--keep DIR` (a new or empty folder) keeps the checked-out
Project as `DIR/project.json` and the new run as `DIR/run`.

```json
{"status": "REPRODUCED", "node_id": "062e...", "label": "s1·2", "reason": null, "compared": 1, "different": 0,
 "items": [{"id": "spot_radius", "metric": "beam_radius_mm", "unit": "mm", "recorded": 0.0196306, "got": 0.0196306,
            "difference": 0.0, "relative_difference": 0.0, "value_kind": "EXACT", "status": "PASS",
            "got_status": "PASS", "rule": "exact", "same": true}],
 "engine": {"build_id": "...", "recorded_build_id": "..."},
 "tolerance": {"relative": 1e-09, "absolute": 1e-12, "applies_to": "..."},
 "run": {"exit_code": 0, "result_hash": "...", "recorded_result_hash": "..."}, "kept": null,
 "requirement": "d-66dcbdce1ad4", "workspace": "..."}
```

| `status` | Exit | It means |
| --- | --- | --- |
| `REPRODUCED` | 0 | every compared metric is the same |
| `DIFFERENT` | 1 | at least one metric differs (`different` counts them, and their items have `same` false), or the Engine did not finish a run of the design this time (`run.exit_code`, `run.stderr`) |
| `NOT_COMPARABLE` | 0 | nothing could be compared; `reason` says why and what to do |

Each item gives the recorded value (`recorded`), the new one (`got`), their `difference` and
`relative_difference`, and the `rule` that was applied. A value the Engine states as `EXACT`, recorded with the
same Engine build, must be equal; any other value is compared within the `tolerance` the answer states (relative
1e-9, absolute 1e-12). `NOT_COMPARABLE` is not a failure. Its reasons: the node records no metrics (a node
committed without a run, a study's node), another Engine build recorded them, the Engine's input for the design
is no longer what it was (another catalog, for example), the node cannot be checked out, or none of its metrics
is a target of the design.

## Metrics and provenance

`--run RUN_DIR` takes the metrics from a saved run of the same Project. The kit reads the run's files once
(`manifest.json`, the files it lists and `run_stopped.json`) and asks the Engine whether those bytes are current for
the Project the commit loaded (`os-optics results freshness`, with the files verified against the manifest); the
metrics, the provenance and the archived evidence come from the same bytes. A run of another Project, one whose files
changed, or one replaced while it was read (its files no longer match the manifest read) is refused with
`METRICS_STALE` (details `freshness`, `reasons`, the run's and the Project's hash); the Project file is not read
again, so replacing it during the commit cannot attach another design's run. A run of a Project with configurations
is refused with `RUN_NOT_READABLE`. Each target of the run becomes one metric item: `id`, `metric`, `value`, `unit`,
`bounds`, `value_kind` (`EXACT`, `BOUNDED`, ...), `value_basis`, `status` and `assessment` (`MET`, `UNMET`,
`INDETERMINATE`, `NOT_APPLICABLE`), as the run states them. The run's `manifest.json`, `local_validation.json` and
`simulation_result.json` are archived as artifacts (roles `run.manifest`, `run.record`, `run.result`); their
SHA-256 digests are the `evidence` of the provenance block: the hashes of archived bytes, which `verify` re-hashes.
Beside them the block states the run's identity: `source: "run"`, the Project hash (osc1), the Engine input and
result hashes, the Engine build and version, the catalog version and `freshness: "CURRENT"`; `verify` checks those
against the archived record.

`--metrics M.json` takes them from a file you write, for values from another evaluator or a measurement:

```json
{"project_hash": "<osc1 hash of the committed Project>",
 "engine_build_id": "...", "catalog_version": null,
 "metrics": [{"id": "spot_radius", "metric": "beam_radius_mm", "value": 0.0197, "unit": "mm",
              "bounds": {"maximum": 0.03}, "value_kind": "EXACT", "assessment": "MET"}]}
```

`metrics` is a list of items or an object keyed by `id`. Without `project_hash` the file is refused
(`METRICS_INVALID`); with another Project's hash, `METRICS_STALE` (reason `PROJECT_CHANGED`). Units, bounds,
`value_kind` and `value_basis` are kept as given (`bounds` is an object or null); the file is archived with role `metrics`. `--run` and
`--metrics` exclude each other; a commit with neither records `metrics: null`.

`diff` marks the metrics `comparable` only when both nodes were evaluated with the same Engine build and the same
catalog (a run's own `catalog_version`, null for a catalog-free run; a metrics file without `engine_build_id` or
`catalog_version` counts as computed with the committing node's Engine and catalog); otherwise `reasons` lists
`ENGINE_BUILD_DIFFERS`, `CATALOG_DIFFERS` or `NO_METRICS`. Per item, `delta`
(`b - a`) is given only when the metrics are comparable, both values are `EXACT` and the units are equal.

## Artifacts

`--artifact ROLE=FILE` archives any file (repeatable). A role matches `[a-z][a-z0-9_.-]{0,63}`
(`ARTIFACT_ROLE_INVALID` otherwise); a missing file is refused with `INPUT_NOT_FOUND`. The bytes are stored once
under `artifacts/<first two hex>/<sha256>.<ext>` (`ext` from the file suffix, else `bin`), and the node lists
`{role, sha256, size, ext, name}`. Roles are open metadata: readers keep roles they do not know. The kit itself
uses `run.manifest`, `run.record`, `run.result`, `metrics`, `resource` and `study.result` (the result summary of
a finished study).

The viewer reads two more roles, `viewer_scene_json` and `viewer_snapshot_json` (either may be a `.gz` file), as a
node's archived viewer evidence: `os-optics-kit view --tree` shows the tree in both pages, and a node at
`/audit?node=<id>` (see [the viewer guide](viewer.md#the-design-tree---tree)).

### Prescription lineage

`os-optics-kit node commit P.json --prescription original.dat --architecture doublet` archives the original
bytes as an artifact and binds their SHA-256 to this node. Add `--physical-parent SHA256` for each declared
parent prescription. `--parent REF` still names a Project edit parent. A shared Project, a matching label or a
reused method never creates a physical edge. Keep the evidence for a declaration with `--artifact note=notes.md`.

`os-optics-kit node lineage` checks the archived bytes across all stored nodes. `files` counts node-to-file
references, `unique_prescriptions` counts distinct byte digests and `architecture_labels` lists explicit labels.
`unclassified` and `conflicting_labels` identify digests needing classification. A parent digest without indexed
bytes appears as `missing`. An indexed parent establishes byte availability only. Use `node verify` to check
the Project edit parents and all evidence. `node diff A B` reports `prescriptions.same_bytes` separately from
`same_project`, with null when only one original was supplied.

Before migrating local records, call `tree.audit_prescriptions(records)` from `os_optics_kit`. Supply one
dictionary per source file with `path`, optional expected `sha256`, optional `architecture` and a list of parent
digests in `parents`. This read-only inventory counts distinct paths, checks the supplied digests and ignores
unrelated fields such as old scores. Map only documented physical links. Commit selected originals with their
corresponding native Projects and record reusable methods in the [team ledger](design-team.md).

## Relative resources

A Project can name a file beside it: an LCOS or DMD pattern `{"kind": "FILE", "file_name": "slm.npy", "sha256":
...}` (`os-optics-kit modulator place` and `set-pattern` write one). The Engine reads it from the directory of the
Project file, and the tree uses the same base:

- `commit` reads each `file_name` from the Project file's directory, checks its SHA-256 against the Project, archives
  it (role `resource`) and lists it in `identity.resources` (`path`, `sha256`, `size`, `kind`, `pointer`).
- `checkout` writes each resource to the directory of `--out` under its `path`, with the same rule as the Project
  (an existing different file needs `--overwrite`), so the checked-out Project runs as it is.

Refusals: `RESOURCE_MISSING` when the file is not beside the Project at commit time (details `path`, `pointer`,
`base`) or its archived copy is gone at checkout (`path`, `sha256`); `RESOURCE_HASH_MISMATCH` when the file is not
the one the Project binds; `RESOURCE_UNSUPPORTED` for a `file_name` that is not a plain name (a directory part,
`..`, an absolute path) and for any other Project member that names a file (`file`, `path`, `uri`, `url`, `*_file`,
`*_path`, ...), so that a reference the tree cannot carry is never dropped silently.

## Events, recovery and concurrent writers

`events.jsonl` journals every change of a ref, one JSON object per line:
`{"schema": "os-optics-kit.tree.event", "v": 1, "seq": 7, "t": "2026-12-11T12:00:00Z", "type": "commit", ...}`.
Types: `commit` (`branch`, `old`, `new`, `node_id`, `parents`, `project_hash`, `summary`, `changes`), `ref`
(`branch`, `old`, `new`, `node_id`), `head` (`old`, `new`, `node_id`) and `gc` (`removed`, `grace_s`). `seq` is
gap-free across the workspace. Readers order by `seq`, skip types they do not know, and hold an unfinished last line
(no newline yet) until it is complete or recovered.

`node layout docked|floating|minimized [--reason TEXT]` journals a `ui.layout` event (`chat_mode`, `reason`) that
changes no ref. It is a presentation hint for a workbench that shows the agent's conversation next to the Viewer: an
agent emits `floating` or `minimized` before a long study or optimization and `docked` when it is done. A workbench
may follow it, the user's own choice wins, and it never changes design data (`tree.layout(chat_mode, reason=None)`).

A commit publishes first, without the lock: resources, evidence and artifacts, the object, then the node, each
written to `tmp/`, flushed and moved into place without overwriting (an existing valid file is reused). Then, under
a short workspace lock, it runs a ref transaction:

1. allocate `seq` = the last sequence number + 1;
2. write the intent `tmp/intent.json` (`seq`, the ref, its old and new value, the full event);
3. replace the ref file: **this write makes the commit visible**;
4. append the event line and flush it to disk;
5. remove the intent.

Every lock acquisition first recovers: an event line cut short (no final newline) is truncated; a left-over intent
is rolled forward when the ref already holds its new value (its event is appended), rolled back when the ref still
holds the old value (no event; the sequence number stays free), and dropped otherwise. An interrupted commit is
therefore either visible with its event or absent; its published files are unreachable until `gc` removes them.
Refs, `HEAD` and the intent are written to a temporary file, flushed and renamed over the old one.

Before an append that would take `events.jsonl` past 8 MiB, the file is renamed to `events/<first seq>.jsonl`
(20 digits) and a new `events.jsonl` starts; its first event's `seq` is the last `seq` of the rotated segment
+ 1. After a crash between the rename and the append there is no `events.jsonl`, and the next sequence number is
read from the newest segment, so the sequence stays gap-free. (`OS_OPTICS_KIT_TREE_ROTATE_BYTES` lowers the size for
tests.)

The lock is a byte lock on `.os-optics/lock`, held only for recovery, the compare-and-swap check, the closure check
and the ref transaction. A writer waits up to 30 s, then refuses with `TREE_LOCK_BUSY`. A file system without byte
locks (some network shares) is refused with `TREE_LOCK_UNAVAILABLE`: keep the workspace on a local disk. A process
that may not write the workspace (a host's read-only sandbox, a read-only folder or file) is refused at once with
`WRITE_DENIED`, whatever the command was about to write. Reads take no lock and write nothing, so `requirement list`,
`node status`, `log`, `show`, `diff`, `solution list` and `verify` answer there as usual; `gc --dry-run` then
reports without the lock, says `"read_only": true`, and leaves what a stopped writer left for the next writer.

`gc` removes nodes, objects and artifacts that no branch and no `HEAD` reaches, and left-over files in `tmp/`, once
they are older than the grace period (`--grace`, default `1h`; `90s`, `30m`, `2d` or seconds). `--dry-run` lists
what is eligible and removes nothing. Collection is safe next to writers: a writer publishes before it takes the
lock, so its new files are recent and kept by the grace period; reusing an existing file refreshes its time; and a
commit re-checks, under the lock, that its node, object and artifacts are present, republishing any that a
collection removed. Even `--grace 0` never leaves a ref to a missing file. `gc` never touches `solutions/`,
`marks.jsonl` or `provenance.jsonl`, and whatever the refs say it keeps (with their ancestors) the node a solution
record starts from and every milestone: a node that carries a mark, and a node somebody committed on purpose
whose milestone was not withdrawn. So a milestone a solution was moved back past stays; `node unmark REF
milestone` releases it. Its result counts them under `pinned`.

## Refusal codes

| Code | When |
| --- | --- |
| `TREE_NOT_FOUND` | nothing is recorded in the workspace yet (`commit` and `solution start` begin a record), or the workspace has requirements and no current one (`requirements` lists them: `os-optics-kit requirement use ID`) |
| `REQUIREMENT_NOT_FOUND` | `--requirement` names no requirement of the workspace (`requirements` lists the ones it has) |
| `REQUIREMENT_HOST_OWNED` | inside a host, `--requirement` names another requirement than the bound one: leave it out, or switch with the host's `requirement` tool (actions `continue`, `new`) |
| `SOLUTION_NOT_FOUND` | `solution status`, `solution title`, `status --solution` or `verify --solution` names no solution (`solutions` lists them) |
| `SOLUTION_REQUIRED` | `commit` without `--branch` in a tree with several solutions and no current one |
| `SOLUTION_NAME_TAKEN` | a new solution's name and all its suffixed names are taken |
| `VARIANT_BASELINE_PROTECTED` | inside a host, a commit or ref update would move another solution than the one the process is bound to ("you are bound to solution X of requirement Y; B is another solution: commit without --branch, or change solution with the host's `requirement` tool (action solution)"); or a process bound to a requirement without a solution of its own (an earlier host) would continue the solution the host bound another conversation to: the message names the `node commit FILE --branch NAME` to give on every commit, or the host's `requirement` tool |
| `SOLUTION_BRANCH_MISSING` | a commit to a solution whose stored nodes have lost their branch file: restore it with the `node ref NAME NODE` the message names |
| `TREE_VERSION_UNSUPPORTED` | `VERSION` names another schema version (`found`, `supported`) |
| `TREE_OBJECT_CORRUPT` | a stored object, node, artifact, ref, event or `VERSION` does not validate (`kind`, `path`, `expected`, `actual`); for a ref or `VERSION` the message names the `node verify --repair` that restores it |
| `TREE_OBJECT_MISSING` | a file a node references is gone (`kind`, `path`) |
| `TREE_LOCK_BUSY` | another writer held the lock for 30 s |
| `TREE_LOCK_UNAVAILABLE` | the file system offers no byte locks |
| `READ_DENIED` | this process may not read an input or the workspace; the message names the closed file or folder |
| `WRITE_DENIED` | this process may not write the workspace or the file a command writes (a read-only sandbox, folder or file); the message keeps the system's words ("Permission denied", "Read-only file system"); reads still work |
| `REF_CHANGED` | a compare-and-swap found another head (`branch`, `expected`, `actual`) |
| `REF_NOT_FOUND`, `REF_AMBIGUOUS` | a reference names nothing ("'X' is no solution, node id or unique node-id prefix (6 or more hex characters); a label such as s1·3 is not a reference: give the node_id that 'node log SOLUTION' lists beside it (SOLUTION~N counts back from the solution's newest node)"), or several nodes (`candidates`) |
| `NODE_NOT_FOUND` | a node ID (a reference or a parent) is not in the tree, e.g. removed by `gc` meanwhile |
| `HEAD_DETACHED` | `commit` without `--branch` while `HEAD` is a node ID: give `--branch` |
| `BRANCH_NAME_INVALID` | the solution name breaks the rule above |
| `METRICS_STALE` | the run or metrics file is not of the committed Project |
| `METRICS_INVALID`, `RUN_NOT_READABLE` | the metrics file or the run directory cannot be read |
| `RESOURCE_MISSING`, `RESOURCE_HASH_MISMATCH`, `RESOURCE_UNSUPPORTED` | see Relative resources |
| `ARTIFACT_ROLE_INVALID`, `INPUT_NOT_FOUND` | a bad role, a missing file |
| `ARGUMENTS_INVALID` | `--run` with `--metrics`, `abandoned` without `--reason`, `--no-mark` with `--mark milestone`, `checkout --out` named like a resource, or another invalid combination |
| `OUTPUT_EXISTS` | `checkout --out` (or a resource beside it) exists with other bytes |

An invalid Project is refused with the Engine's own code (`PROJECT_INVALID`, ...). `os-optics-kit requirement`
adds `REQUIREMENT_HOST_OWNED` for `new`, `use` and `set` inside a host (the host's `requirement` tool does
these: `new`, `continue`, `rename`), and `REQUIREMENT_NOT_FOUND`.

## Python API

The CLI calls the same functions:

```python
from os_optics_kit import tree

base = tree.commit("baseline.json", message="baseline", run="run-baseline", workspace=".")
started = tree.solution_start("cand-a", start=base["node_id"], title="Biconvex L1", workspace=".")
cand = tree.commit("cand-a.json", branch=started["solution"], run="run-a", workspace=".")
print(tree.resolve("cand-a~1", workspace=".") == base["node_id"])
print(tree.diff(base["solution"], "cand-a", metrics_only=True, workspace=".")["metrics"]["comparable"])
print([s["name"] for s in tree.status(workspace=".")["solutions"]])
tree.checkout("cand-a", "picked/project.json", workspace=".")
for event in tree.read_events(workspace=".", after_seq=0):
    print(event["seq"], event["type"])
```

`tree` exports `commit`, `checkout`, `diff`, `log`, `show`, `resolve`, `set_ref`, `gc`, `layout`, `verify`,
`status`, `mark`, `solution_start`, `solution_list`, `solution_status`, `solution_title`, `read_events`, `schema`,
`open_tree`, `open_store` and `TreeStore`, and the constants `STORE_DIR` (`.os-optics`), `SCHEMA_VERSION` and
`ROTATE_BYTES`. `node reproduce` is `os_optics_kit.tree.api.reproduce(ref, keep=None)`. Every function takes
`workspace=` and `requirement=` (an id, or `None` for the workspace-wide tree; left out: the bound or current
requirement). They raise `os_optics_kit.workflow_common.WorkflowError` with
the codes above (`.code`, `.details`).

## Schemas and the shared fixture

`os-optics-kit node schema tree|node|event|artifact` prints the JSON Schemas (draft 2020-12) of `VERSION`, a node,
an event and an artifact reference. The repository publishes them, and a CLI-generated tree with three branches
and 20 nodes, under [docs/design-tree](../design-tree/README.md), for programs that read a tree without importing
the kit.
