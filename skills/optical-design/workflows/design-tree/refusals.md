# design-tree: refusals

A refused `node` or `requirement` command prints `{"error":{"code","message"}}`, exits 4,
changes nothing. Do the next step once. Never repeat a command unchanged.

| Code | It means | Do next |
| --- | --- | --- |
| `TREE_NOT_FOUND` | nothing recorded here yet | run, then `node commit`; if the error lists `requirements`, `requirement use ID` |
| `REQUIREMENT_NOT_FOUND` | no requirement has that id | an id from `requirements` in the error, or `requirement new --name NAME` |
| `REQUIREMENT_HOST_OWNED` | the host keeps this conversation's requirement | leave `--requirement` out; else the host's `requirement` tool |
| `SOLUTION_NOT_FOUND` | no solution has that name | a name from `solutions` in the error, or `node solution start NAME` |
| `SOLUTION_REQUIRED`, `HEAD_DETACHED` | no current solution (several, or a node checked out) | add `--branch NAME` |
| `SOLUTION_NAME_TAKEN`, `BRANCH_NAME_INVALID` | taken (with all suffixes), or not `[a-z0-9][a-z0-9._-]*` (at most 63) | choose another name |
| `SOLUTION_BRANCH_MISSING` | its branch file is lost | once, the `node ref` in `message` |
| `VARIANT_BASELINE_PROTECTED` | `--branch` is not your bound solution, or the default is another conversation's | commit without `--branch` or with the one `message` names; to switch: the host's `requirement` tool |
| `REF_NOT_FOUND` | REF names no node (a label is no REF; a new solution has none yet) | the label's `node_id` in `node log SOLUTION` (not `node status`); `SOLUTION~N`: N back from newest |
| `REF_AMBIGUOUS` | several nodes have that prefix | more characters (`candidates`) |
| `NODE_NOT_FOUND` | that node is not stored | one from `node log` |
| `REF_CHANGED` | another writer moved the solution | `node status`; on your solution, commit again |
| `METRICS_STALE` | the run is not of this Project | run again; commit that run |
| `RUN_NOT_READABLE`, `METRICS_INVALID` | an unusable run folder or metrics file | give a finished run; a metrics file needs `project_hash` |
| `PROJECT_INVALID` | the Engine refuses the Project | `os-optics project check P.json`, fix it |
| `RESOURCE_MISSING`, `RESOURCE_HASH_MISMATCH`, `RESOURCE_UNSUPPORTED` | a pattern file absent, changed or elsewhere | put the right file beside P |
| `INPUT_NOT_FOUND`, `ARTIFACT_ROLE_INVALID`, `ARGUMENTS_INVALID` | a missing file, a malformed role or bad options | fix what `message` names |
| `OUTPUT_EXISTS` | `checkout --out` would replace content | other `--out` or `--overwrite` |
| `TREE_LOCK_BUSY`, `TREE_PUBLISH_FAILED`, `REQUIREMENT_NOT_CREATED` | another process was in the way | once more, else report it |
| `TREE_LOCK_UNAVAILABLE` | no file locks here (a network share) | a workspace on a local disk |
| `WRITE_DENIED` | no writing there; reads work | the person chose Read Only: tell them; no requirement chosen yet: as `REQUIREMENT_CHOICE`; bound, outside the working folder: write in it or tell the person; else a folder you may write |
| `TREE_OBJECT_CORRUPT`, `TREE_OBJECT_MISSING` | a stored file damaged or gone | `node verify`; go on from an intact node; tell the user |
| `TREE_VERSION_UNSUPPORTED` | a newer kit wrote it | upgrade the kit |
| `DESIGN_ID_INVALID`, `DESIGN_WORKSPACE_MISMATCH` | bad host settings, or another `--workspace` | leave `--workspace` out; else report it |

`node verify`, `node reproduce`: findings (`tools/node/check.md`); reproduce can be refused with `WRITE_DENIED`.
`REQUIREMENT_CHOICE` (host): the lead picks with the `requirement` tool (`continue`,
`new`); a helper tells its lead, stops writing (`workflows/design-tree/parallel.md`).
