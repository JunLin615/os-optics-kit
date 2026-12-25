# Design tree: schemas and shared fixture

The published contract of the design tree that `os-optics-kit node` writes, for programs that read a tree without
importing the kit (viewers, chat front ends, other languages). The user guide is
[docs/en/design-tree.md](../en/design-tree.md) ([简体中文](../zh-CN/design-tree.md));
[how work is organised](../en/requirements-and-solutions.md)
([简体中文](../zh-CN/requirements-and-solutions.md)) explains the words used here: requirement, solution, node,
milestone.

A tree belongs to a requirement: its root is `<workspace>/.os-optics/designs/<id>/`, beside the requirement's
registration `design.json`. The workspace-wide tree of earlier kits has the same layout with `<workspace>/.os-optics/`
itself as its root; the kit keeps reading and writing it where it holds nodes (`node ... --requirement none` names
it), and the fixture here is one. Everything below is relative to a tree root.

`design.json` (schema `os-optics.design`, `v` 1) registers the requirement: its `id`, a short `name`, the full
statement `requirement`, and `revisions` (`[{"at", "requirement", "by"}]`: the earlier statements, oldest first,
each with the time it was replaced and who replaced it). `original` (`{"requirement", "by"}`) is the first statement
and who wrote it ([what a host writes](#write-designjson-from-a-host)). `by` is `"user"` or `"assistant"`, and absent
where nobody recorded it: read that as unknown. A registration written before these fields has `title` and `spec`
instead: read the name as `name`, else `title`, and the statement as `requirement`, else `spec`. Storage keeps the
word "design" for what is now called a requirement (`designs/`, `design.json`, ids `d-...`). Outside a host,
`<workspace>/.os-optics/current.json` (`{"schema": "os-optics-kit.current", "v": 1, "requirement", "solution",
"updated_at"}`) names the requirement and solution the workspace's commands use.

| Path | Content |
| --- | --- |
| `schemas/tree.schema.json` | `VERSION` (`os-optics-kit.tree`, version 1) |
| `schemas/node.schema.json` | a node document (`os-optics-kit.tree.node`, version 1) |
| `schemas/event.schema.json` | one line of `events.jsonl` (`os-optics-kit.tree.event`, version 1) |
| `schemas/artifact.schema.json` | one artifact reference of a node, and where its bytes are stored |
| `fixture/.os-optics/` | a workspace-wide tree generated with the kit CLI (kit 0.7.0): three branches, 20 nodes |
| `fixture-index.json` | the fixture's node labels, node IDs, branches, counts and the Engine and catalog it used |

The schema files are exactly what `os-optics-kit node schema tree|node|event|artifact` prints (JSON Schema draft
2020-12), with a final newline; the kit's tests compare them both ways.

## Write `design.json` from a host

A host keeps the registrations of the conversations it binds. It writes the file by atomic replacement and keeps every
member it does not know. For the statement:

1. **First statement.** When a requirement gets its first non-empty statement, on creation or later, write
   `"original": {"requirement": <the full statement>, "by": <author>}`. Never change or drop `original` afterwards.
2. **Changed statement.** Append `{"at": <now>, "requirement": <the statement being replaced>, "by": <who makes this
   change>}` to `revisions`, keep the newest 20, and leave the entries already there as they are, `by` included. `by`
   belongs to the change made at `at`, so it names the author of the statement that comes next, not of the text in the
   same entry. Clearing a statement and stating it again are two changes: the second entry has an empty `requirement`.
3. **Author.** `"user"` when the person entered the text in the host's own interface, `"assistant"` when a tool call or
   a command of the assistant did. Leave `by` out when the host cannot tell.
4. **Earlier records.** Add no `by` to entries that lack it. A record without `original` still shows its first
   statement while `revisions` has fewer than 20 entries: the oldest entry, or `requirement` when there is none. Copy
   that into `original`, without `by`, at the next change. With 20 entries the first statement may be gone: leave
   `original` out.

The Kit does the same outside a host (`requirement new` and `requirement set`, `--by`, default `assistant`), and
`os_optics_kit.design_scope.requirement_view` reads all of these forms.

## Read a tree without the kit

Everything a reader needs is in files; open them read-only and never write into a tree (writers take the workspace
lock through the kit's CLI or Python API).

1. `VERSION`: JSON with `schema == "os-optics-kit.tree"` and `schema_version == 1`. Stop on anything else.
2. `refs/heads/<branch>`: a node ID (64 lowercase hex digits) and a newline. A branch is a solution's newest node.
   Skip a file whose name is no branch name (`[a-z0-9][a-z0-9._-]{0,62}`), such as `s1~damaged`, the unreadable file
   a repair kept.
   `refs/HEAD`: `ref: refs/heads/<branch>` and a newline (symbolic), or a node ID and a newline (detached). A tree
   has no `refs/HEAD` until its first node; in a tree of an earlier kit it may name a branch that does not exist yet.
3. `nodes/<node_id>.json`: the node (`schema`, `schema_version`, `node_id`, `identity`, `recorded`). `node_id` equals
   the file stem; it is the SHA-256 of `identity` as Python's `json.dumps(identity, sort_keys=True,
   separators=(",", ":"), ensure_ascii=True)` writes it. A reader whose JSON writer formats numbers differently
   compares the stem and does not recompute it. `identity.parents` links the graph (first parent first; `[]` for a
   root).
4. `objects/<hash[:2]>/<hash>.json`, with `hash = identity.project.hash` (the Engine's `osc1` Project hash): the
   Project. Its SHA-256 and size equal `identity.project.sha256` and `size`.
5. `artifacts/<sha256[:2]>/<sha256>.<ext>` for each `identity.artifacts[]` entry (`role`, `sha256`, `size`, `ext`,
   `name`): the archived bytes; check SHA-256 and size. Roles are open: keep the ones you do not know. The kit
   writes `run.manifest`, `run.record`, `run.result` (run evidence; their digests are
   `identity.metrics.provenance.evidence`), `metrics` (a metrics file), `resource` (a file the Project names,
   listed in `identity.resources` with its relative `path`) and `study.result` (the result summary of a finished
   study, on the one node the kit records for it).
6. Events: read the rotated segments `events/*.jsonl` in name order, then `events.jsonl`. Each complete line (ending
   in a newline) is one event; hold an unfinished last line (no newline yet) until it is complete; order by `seq`
   (gap-free from 1); skip a `type` you do not know. Known types: `commit`, `ref`, `head`, `gc`. `project_hash` is
   the Project of the node an event names; `ref` and `head` events of earlier kits lack it.
7. `provenance.jsonl` (optional): one line per commit, `{"v": 1, "node", "branch", "actor", "run", "at"}`, and
   `"auto": true` with `"kind": "run" | "study"` on a commit the kit made by itself for a finished run or study.
   Skip a line you cannot use and an unfinished last line.
8. `solutions/<name>.json` (optional): one immutable record per solution, `{"schema":
   "os-optics-kit.tree.solution", "v": 1, "name", "title", "from": {"node"} | null, "created_by", "created_at",
   "origin": "start" | "commit"}`; `from` null: it starts from the requirement. A tree without records (the fixture)
   has the solutions its branches and `commit` events name: a node belongs to the branch of its first `commit`
   event (else of its first provenance line), and a solution starts from the first parent of its first node when
   that parent belongs to another solution.
9. `marks.jsonl` (optional), folded in file order, the newest line winning: `{"v": 1, "kind": "solution.status",
   "solution", "status": "active" | "abandoned" | "chosen", "reason", "actor", "at"}` (none: `active`; one solution
   is `chosen`), `{"kind": "solution.title", "solution", "title", ...}` and `{"kind": "node.mark", "node", "mark":
   "milestone" | "delivery", "on": true | false, "message", ...}`. A node without a `milestone` line is a milestone
   unless every provenance line of it is automatic. Skip a line you cannot use.
10. Ignore `lock` and `tmp/`.

A minimal reader with the standard library:

```python
import json
from pathlib import Path

store = Path("docs/design-tree/fixture/.os-optics")
version = json.loads((store / "VERSION").read_text(encoding="utf-8"))
assert (version["schema"], version["schema_version"]) == ("os-optics-kit.tree", 1)
heads = {ref.name: ref.read_text(encoding="utf-8").strip() for ref in (store / "refs" / "heads").iterdir()
         if not ref.name.startswith(".") and "~" not in ref.name}
nodes = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (store / "nodes").glob("*.json")}
segments = sorted((store / "events").glob("*.jsonl")) if (store / "events").is_dir() else []
events = []
for segment in [*segments, store / "events.jsonl"]:
    if segment.is_file():
        complete = segment.read_bytes().decode("utf-8").split("\n")[:-1]  # drop an unfinished last line
        events += [json.loads(line) for line in complete if line]
events = sorted((e for e in events if e["type"] in {"commit", "ref", "head", "gc"}), key=lambda e: e["seq"])
for branch, node_id in sorted(heads.items()):
    print(branch, node_id[:12], nodes[node_id]["identity"]["edit"]["message"])
```

## The fixture

The fixture is a small optical design family, catalog-free so that it regenerates anywhere: a 532 nm Gaussian
beam reflects off a 64 x 64 pixel LCOS phase modulator and is focused by a singlet lens (constant index 1.5) onto
the plane `focus`. Targets: `spot_radius` and `waist_offset` on `focus`, `pupil_radius` before the lens, and on
`cand-b` also `spot_u` (where the steered spot lands). `fixture-index.json` maps the labels below to node IDs.

| Branch | Nodes | What they show |
| --- | --- | --- |
| `main` | `m01` ... `m08` | `m01` the root baseline (with a `note` artifact); `m02` one radius edit (exactly one pointer); plane, waist and lens moves; `m07` a Project change with no metrics; `m08` the same Project as `m07`, with metrics |
| `cand-a` | `a01` ... `a06` | forks from `m03` (a sibling of `b01`); lens changes; `a01` adds a surface radius (a `note` artifact); `a05` takes its metrics from a metrics file (`provenance.source: "file"`) |
| `cand-b` | `b01` ... `b06` | created with `node ref cand-b <m03> --expect none`; FILE phase patterns on the LCOS (the relative resource `slm.npy`); `b01` adds the `spot_u` target and a `report` artifact; `b04` (a vortex) has `INDETERMINATE` metrics with null values |

Every node except `m07` has metrics: from an Engine run, with the run's evidence archived, and for `a05` from a
metrics file (archived as its evidence). All nodes share one Engine build and one catalog identity, so every pair of
nodes with metrics compares (`node diff A B --metrics-only` gives deltas). The events are `commit` events, one `ref` event (the creation of `cand-b`) and two `head` events
(`node checkout cand-b`, then `node checkout main`; `HEAD` ends on `main`). Timestamps are synthetic: one minute
apart from 2026-01-01T00:00:00Z; `recorded.host` and `pid` are null. The committed fixture is a tree as kit 0.7.0
left it: it has no `provenance.jsonl`, `solutions/` or `marks.jsonl`, so it also shows how such a tree reads
(`node solution list` and `node status` derive its three solutions; every node is a milestone).

To run kit commands on the fixture, copy it first: commands that write (`checkout` moves `HEAD`, `commit`, `ref`,
`gc`) change the tree. Git keeps no empty directory, so a fresh copy has no `tmp/`; the kit creates it when needed.

```bash
cp -r docs/design-tree/fixture fixture-copy
os-optics-kit node log --all --graph --workspace fixture-copy
os-optics-kit node diff cand-a cand-b --metrics-only --workspace fixture-copy
```

## Regenerate

```bash
python scripts/design_tree_fixture.py --write
python scripts/design_tree_fixture.py --check
```

`--write` replaces `fixture/`, `schemas/` and `fixture-index.json`; `--check` generates them in a temporary
directory and compares the bytes with the committed files (exit 1, listing every difference; exit 0 when
identical); `--out DIR` writes them elsewhere. The script builds the source Projects and their runs in a temporary
directory, writes the tree only through `os-optics-kit node commit`, `node ref` and `node checkout` in child
processes (with `--requirement none`: the workspace-wide tree), and deletes the inputs and runs before it verifies
every node with `node show`. A tree generated now also holds `provenance.jsonl` and `solutions/`. It sets
`SOURCE_DATE_EPOCH` for each child, an empty catalog store and an unreachable catalog URL (no network).

The bytes are deterministic for a given Engine build, catalog identity and kit version:

- Node IDs pin the Engine (`identity.engine.build_id`) and the catalog identity (`identity.catalog`, here an empty
  store: `null`), and the metrics values the Engine computed; another Engine build gives other node IDs and other
  object, evidence and event bytes. `fixture-index.json` records the Engine and catalog the fixture was made with.
- `recorded.kit_version` is part of each node file, so a new kit version changes the node files (not the IDs);
  regenerate the fixture with the version change.

The files are byte-exact: a checkout that converts line endings breaks their hashes.
