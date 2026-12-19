# design-tree: refusals

A refused `node` or `requirement` command prints `{"error":{"code","message",...}}` on stderr, exits 4 and
changes nothing. Do the next step once. Never repeat a command unchanged.

| Code | It means | Do next |
| --- | --- | --- |
| `TREE_NOT_FOUND` | nothing is recorded here yet | run, then `node commit`; if the error lists `requirements`, `requirement use ID` |
| `REQUIREMENT_NOT_FOUND` | no requirement has that id | an id from `requirements` in the error, or `requirement new --name NAME` |
| `REQUIREMENT_HOST_OWNED` | the host keeps this conversation's requirement | leave `--requirement` out; else the host's `requirement` tool |
| `SOLUTION_NOT_FOUND` | no solution has that name | a name from `solutions` in the error, or `node solution start NAME` |
| `SOLUTION_REQUIRED` | several solutions and none is current | add `--branch NAME` |
| `SOLUTION_NAME_TAKEN` | the name and all its suffixes are used | choose another name |
| `BRANCH_NAME_INVALID` | not a solution name | `[a-z0-9][a-z0-9._-]*`, at most 63 characters |
| `SOLUTION_BRANCH_MISSING` | its branch file is lost | once, the `node ref` in `message` |
| `VARIANT_BASELINE_PROTECTED` | `--branch` is not your bound solution, or the default is another conversation's | commit without `--branch`, or with the one `message` names; to switch: the host's `requirement` tool |
| `REF_NOT_FOUND` | REF names no node (a label is no REF; a new solution has none yet) | the label's `node_id` in `node log SOLUTION` (not `node status`); `SOLUTION~N`: N back from newest |
| `REF_AMBIGUOUS` | several nodes start with that prefix | give more characters (`candidates`) |
| `NODE_NOT_FOUND` | that node is not stored | one from `node log` |
| `REF_CHANGED` | another writer moved the solution | `node status`; on your own solution, commit again |
| `HEAD_DETACHED` | a single node is checked out, no solution | add `--branch NAME` |
| `METRICS_STALE` | the run is not of this Project | run it again, commit with that run |
| `RUN_NOT_READABLE`, `METRICS_INVALID` | the run folder or metrics file cannot be used | give a finished run; a metrics file needs `project_hash` |
| `PROJECT_INVALID` | the Engine refuses the Project | `os-optics project check P.json`, fix it |
| `RESOURCE_MISSING`, `RESOURCE_HASH_MISMATCH`, `RESOURCE_UNSUPPORTED` | a pattern file is absent, changed or elsewhere | put the right file beside P |
| `INPUT_NOT_FOUND`, `ARTIFACT_ROLE_INVALID` | a missing file; a malformed role | fix the path or the role |
| `ARGUMENTS_INVALID` | options contradict or one is missing | `message` names it |
| `OUTPUT_EXISTS` | `checkout --out` would replace other content | other `--out`, or `--overwrite` |
| `TREE_LOCK_BUSY`, `TREE_PUBLISH_FAILED`, `REQUIREMENT_NOT_CREATED` | another process was in the way | once more, else report it |
| `TREE_LOCK_UNAVAILABLE` | no file locks on this disk (a network share) | put the workspace on a local disk |
| `TREE_OBJECT_CORRUPT`, `TREE_OBJECT_MISSING` | a stored file is damaged or gone | `node verify`; go on from an intact node; tell the user |
| `TREE_VERSION_UNSUPPORTED` | a newer kit wrote it | upgrade the kit |
| `DESIGN_ID_INVALID`, `DESIGN_WORKSPACE_MISMATCH` | bad host settings, or `--workspace` is another folder | leave `--workspace` out; else report it |

`node verify` and `node reproduce` report what they find instead of refusing: `tools/node/check.md`.
`REQUIREMENT_CHOICE` (from the host): the lead chooses with the `requirement` tool (`continue`,
`new`); a helper tells its lead, stops writing (`workflows/design-tree/parallel.md`).
