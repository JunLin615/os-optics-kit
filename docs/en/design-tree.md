# Design tree

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/design-tree.md)

`os-optics-kit node` records design milestones in a tree that lives in the workspace, under `.os-optics/`. A node
holds one Project, its parent nodes, what changed from the first parent, the metrics of a run of it with their
provenance, the Engine and catalog it was evaluated with, and archived files such as the run evidence. Branches name
lines of work (`main`, `cand-a`, ...). Every command is one process that reads and writes files: a coding agent,
a script or a person can record a baseline, branch candidates, compare them and check one out later from a new
process, with no viewer or server running.

## Install and entry points

`python -m pip install os-optics-kit` installs the command. `commit` and `checkout` load and hash Projects with the
Engine `os-optics` (installed with the kit); `node --help` and the `--help` of every subcommand do not import it.

```text
os-optics-kit node commit P.json [--branch BRANCH] [--parent REF|HEAD|none]... [-m MSG]
    [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID] [--workspace DIR]
os-optics-kit node log [REF] [--all] [--graph] [--workspace DIR]
os-optics-kit node show REF [--project] [--workspace DIR]
os-optics-kit node diff A B [--metrics-only] [--workspace DIR]
os-optics-kit node checkout REF --out P.json [--overwrite] [--workspace DIR]
os-optics-kit node ref BRANCH NODE [--expect OLD] [--workspace DIR]
os-optics-kit node gc [--dry-run] [--grace 1h] [--workspace DIR]
os-optics-kit node schema tree|node|event|artifact [--workspace DIR]
```

The workspace is the directory that holds `.os-optics/`. `--workspace DIR` names it; without it, the nearest of the
current directory and its parents that holds `.os-optics/VERSION` is used, else the current directory. Only
`commit` creates a missing tree; every other command except `schema` refuses with `TREE_NOT_FOUND`.

Every command prints one compact JSON document on stdout (`"status": "COMPLETED"`) and exits 0; a refusal prints
`{"error": {"code", "message", ...}}` on stderr and exits 4. `node show --project` prints the Project itself and
`node schema X` the JSON Schema.

## Layout

```text
.os-optics/
  VERSION                         {"schema":"os-optics-kit.tree","schema_version":1}
  lock                            workspace byte-lock file (content irrelevant)
  objects/ab/<project_hash>.json  canonical Project bytes; ab = the first two hex digits
  nodes/<node_id>.json            immutable node document
  refs/heads/<branch>             node ID plus a newline
  refs/HEAD                       "ref: refs/heads/<branch>" (symbolic) or a node ID (detached)
  artifacts/cd/<sha256>.<ext>     archived bytes (run evidence, resources, your own files)
  events.jsonl                    the current event segment
  events/<first_seq>.jsonl        rotated event segments (20-digit first sequence number)
  tmp/                            staging on the same volume; tmp/intent.json is a pending ref update
```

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

Branch names are lowercase so that two names never collide on a case-insensitive disk: `[a-z0-9][a-z0-9._-]*`, at
most 63 characters, no `..`, not ending in `.`, `.lock` or `.tmp`, not a Windows device name (`con`, `nul`, `com1`,
...), not `head` and not 64 hex digits. Anything else is refused with `BRANCH_NAME_INVALID`.

## Worked example: a baseline and two siblings

Record a baseline with the metrics of its run and a note:

```bash
os-optics project run baseline.json --out-dir run-baseline
os-optics-kit node commit baseline.json --branch main -m "baseline" --run run-baseline --artifact note=notes.md
```

```json
{"status": "COMPLETED", "node_id": "5f0c...", "created": true, "ref_updated": true, "branch": "main",
 "old": null, "parents": [], "project_hash": "8a41...", "changes": 0, "metrics": 3, "artifacts": 4,
 "resources": 0, "seq": 1, "workspace": "..."}
```

The first commit creates the tree. `refs/HEAD` starts as `ref: refs/heads/main`. Without `--parent`, a commit's
parent is the head of its branch (or, for a new branch, the node `HEAD` resolves to); `--parent none` makes a root.

Edit one radius in a copy, run it and commit it on `main`; then branch two candidates from that node:

```bash
os-optics project run radius.json --out-dir run-radius
os-optics-kit node commit radius.json --branch main -m "L1 S1 radius 51.5 mm" --run run-radius
os-optics project run cand-a.json --out-dir run-a
os-optics-kit node commit cand-a.json --branch cand-a --parent main -m "biconvex L1" --run run-a
os-optics project run cand-b.json --out-dir run-b
os-optics-kit node commit cand-b.json --branch cand-b --parent main -m "LCOS blaze" --run run-b
```

A radius edit is one field: `changes` of the second node holds exactly one pointer, such as
`/optical_models/0/model/surfaces/0/radius_mm`. Repeating a commit with the same Project, metrics, artifacts and
message returns the same `node_id` with `"created": false` and writes nothing. It still takes the workspace lock
once, so a commit of that node that was interrupted after its ref write is completed (its event appended, reported
in `recovered`) before the repeat reports success.

Inspect and compare:

```bash
os-optics-kit node log --all --graph
os-optics-kit node show cand-a
os-optics-kit node diff cand-a cand-b
os-optics-kit node diff main cand-a --metrics-only
```

`log` lists the nodes reachable from `REF` (default `HEAD`; `--all`: from every branch), children before parents,
each with `node_id`, `parents`, `project_hash`, `message`, `t`, `refs` and its number of metrics; `--graph` adds
`edges` (`[child, parent]`), the branch heads and `HEAD`. `show` prints the node, the refs that point at it and a
`verification` block: it re-hashes the object, every artifact and every resource and reports each, so a damaged
blob is visible without a failure; its `metrics` entry (`ok`, `problems`) checks, without the Engine, that the
metrics belong to the node: the provenance names the node's Project, the archived run record states that Project
and the provenance's Engine input and result hashes, and the archived manifest lists the archived record and result
by their SHA-256 (for a metrics file: the archived file states the node's Project). `diff A B` gives the Project changes with their values (`project.changes`:
`pointer`, `path`, `before`, `after`), the metrics side by side and the artifacts added and removed.

A reference (`REF`, `A`, `B`, `NODE`) is `HEAD`, a branch name, a node ID, or a unique prefix of at least 6 hex
digits (`REF_AMBIGUOUS` lists the candidates), optionally followed by `~N` for the N-th first parent (`main~2`). A
branch name wins over a prefix.

Check a candidate out from a new process, then run it:

```bash
os-optics-kit node checkout cand-a --out picked/project.json
os-optics project run picked/project.json --out-dir run-picked
```

`checkout` verifies the node, its object (SHA-256 and Engine hash) and every archived artifact, writes the Project
to `--out` and its resources beside it, and moves `HEAD`: to the branch when `REF` is a branch name (or `HEAD`),
else to the node ID (detached). An existing `--out` with other bytes is refused (`OUTPUT_EXISTS`) unless
`--overwrite`; identical bytes are fine. Checkout never needs the original run directory: the evidence is in the
tree. Its output names `node_id`, `project_hash`, `out`, `resources` and how many evidence files it verified.

`node ref BRANCH NODE` creates or moves a branch; `--expect OLD` makes it a compare-and-swap (`--expect none`: the
branch must not exist yet). `commit --expect-head ID` does the same for the branch a commit moves. When another
process moved the branch in between, the command refuses with `REF_CHANGED` (`expected`, `actual`) and writes
nothing; read the new head and decide again. A commit without `--parent` expects the branch where it read it
(absent included), so two processes that commit to one branch, or create the same new branch, never overwrite each
other: one of them gets `REF_CHANGED`.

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
uses `run.manifest`, `run.record`, `run.result`, `metrics` and `resource`.

The viewer reads two more roles, `viewer_scene_json` and `viewer_snapshot_json` (either may be a `.gz` file), as a
node's archived viewer evidence: `os-optics-kit view --tree` shows the tree in both pages, and a node at
`/audit?node=<id>` (see [the viewer guide](viewer.md#the-design-tree---tree)).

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
locks (some network shares) is refused with `TREE_LOCK_UNAVAILABLE`: keep the workspace on a local disk.

`gc` removes nodes, objects and artifacts that no branch and no `HEAD` reaches, and left-over files in `tmp/`, once
they are older than the grace period (`--grace`, default `1h`; `90s`, `30m`, `2d` or seconds). `--dry-run` lists
what is eligible and removes nothing. Collection is safe next to writers: a writer publishes before it takes the
lock, so its new files are recent and kept by the grace period; reusing an existing file refreshes its time; and a
commit re-checks, under the lock, that its node, object and artifacts are present, republishing any that a
collection removed. Even `--grace 0` never leaves a ref to a missing file.

## Refusal codes

| Code | When |
| --- | --- |
| `TREE_NOT_FOUND` | no `.os-optics/` in the workspace (only `commit` creates one) |
| `TREE_VERSION_UNSUPPORTED` | `VERSION` names another schema version (`found`, `supported`) |
| `TREE_OBJECT_CORRUPT` | a stored object, node, artifact, ref, event or `VERSION` does not validate (`kind`, `path`, `expected`, `actual`) |
| `TREE_OBJECT_MISSING` | a file a node references is gone (`kind`, `path`) |
| `TREE_LOCK_BUSY` | another writer held the lock for 30 s |
| `TREE_LOCK_UNAVAILABLE` | the file system offers no byte locks |
| `REF_CHANGED` | a compare-and-swap found another head (`branch`, `expected`, `actual`) |
| `REF_NOT_FOUND`, `REF_AMBIGUOUS` | a reference names nothing, or several nodes (`candidates`) |
| `NODE_NOT_FOUND` | a node ID (a reference or a parent) is not in the tree, e.g. removed by `gc` meanwhile |
| `HEAD_DETACHED` | `commit` without `--branch` while `HEAD` is a node ID |
| `BRANCH_NAME_INVALID` | the branch name breaks the rule above |
| `METRICS_STALE` | the run or metrics file is not of the committed Project |
| `METRICS_INVALID`, `RUN_NOT_READABLE` | the metrics file or the run directory cannot be read |
| `RESOURCE_MISSING`, `RESOURCE_HASH_MISMATCH`, `RESOURCE_UNSUPPORTED` | see Relative resources |
| `ARTIFACT_ROLE_INVALID`, `INPUT_NOT_FOUND` | a bad role, a missing file |
| `ARGUMENTS_INVALID` | `--run` with `--metrics`, `checkout --out` named like a resource, or another invalid combination |
| `OUTPUT_EXISTS` | `checkout --out` (or a resource beside it) exists with other bytes |

An invalid Project is refused with the Engine's own code (`PROJECT_INVALID`, ...).

## Python API

The CLI calls the same functions:

```python
from os_optics_kit import tree

base = tree.commit("baseline.json", branch="main", message="baseline", run="run-baseline", workspace=".")
cand = tree.commit("cand-a.json", branch="cand-a", parents=[base["node_id"]], run="run-a", workspace=".")
print(tree.resolve("cand-a~1", workspace=".") == base["node_id"])
print(tree.diff("main", "cand-a", metrics_only=True, workspace=".")["metrics"]["comparable"])
tree.checkout("cand-a", "picked/project.json", workspace=".")
for event in tree.read_events(workspace=".", after_seq=0):
    print(event["seq"], event["type"])
```

`tree` exports `commit`, `checkout`, `diff`, `log`, `show`, `resolve`, `set_ref`, `gc`, `layout`, `verify`,
`read_events`,
`schema`, `open_store` and `TreeStore`, and the constants `STORE_DIR` (`.os-optics`), `SCHEMA_VERSION` and
`ROTATE_BYTES`. They raise `os_optics_kit.workflow_common.WorkflowError` with the codes above (`.code`,
`.details`).

## Schemas and the shared fixture

`os-optics-kit node schema tree|node|event|artifact` prints the JSON Schemas (draft 2020-12) of `VERSION`, a node,
an event and an artifact reference. The repository publishes them, and a CLI-generated tree with three branches
and 20 nodes, under [docs/design-tree](../design-tree/README.md), for programs that read a tree without importing
the kit.
