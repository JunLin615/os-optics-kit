# design-tree: refusals

A refused `node` or `requirement` command prints `{"error":{"code","message",...}}` on stderr, exits 4 and
changes nothing. Do the next step once. Never send the same command again unchanged.

| Code | It means | Do next |
| --- | --- | --- |
| `TREE_NOT_FOUND` | nothing is recorded here yet | run, then `node commit`; if the error lists `requirements`, `requirement use ID` |
| `REQUIREMENT_NOT_FOUND` | no requirement has that id | take an id from `requirements` in the error, or `requirement new --name NAME` |
| `REQUIREMENT_HOST_OWNED` | the host keeps this conversation's requirement | leave `--requirement` out; start, switch or rename with the host's requirement tool |
| `SOLUTION_NOT_FOUND` | no solution has that name | take a name from `solutions` in the error, or `node solution start NAME` |
| `SOLUTION_REQUIRED` | several solutions and none is current | add `--branch NAME` |
| `SOLUTION_NAME_TAKEN` | the name and all its suffixes are used | choose another name |
| `BRANCH_NAME_INVALID` | not a solution name | lowercase letters, digits, `.`, `_`, `-`; at most 63 characters |
| `VARIANT_BASELINE_PROTECTED` | the host bound you to one solution and `--branch` names another | leave `--branch` out; to change solution use the host's requirement tool |
| `REF_NOT_FOUND` | REF names no node (a solution has none before its first commit) | take a label or id from `node status` |
| `REF_AMBIGUOUS` | several nodes start with that prefix | give more characters (`candidates`) |
| `NODE_NOT_FOUND` | that node is not stored | take one from `node status` |
| `REF_CHANGED` | another writer moved the solution meanwhile | `node status`; work on your own solution, then commit again |
| `HEAD_DETACHED` | a single node is checked out, no solution | add `--branch NAME` |
| `METRICS_STALE` | the run is not of this Project | run the Project again, commit with that run |
| `RUN_NOT_READABLE`, `METRICS_INVALID` | the run folder or metrics file cannot be used | give a finished run folder; a metrics file needs `project_hash` |
| `PROJECT_INVALID` | the Engine refuses the Project | `os-optics project check P.json`, fix it |
| `RESOURCE_MISSING`, `RESOURCE_HASH_MISMATCH`, `RESOURCE_UNSUPPORTED` | a pattern file the Project names is absent, changed, or not a plain name beside it | put the right file beside the Project |
| `INPUT_NOT_FOUND`, `ARTIFACT_ROLE_INVALID` | a file is missing; a role is malformed | fix the path; a role is lowercase letters, digits, `_`, `.`, `-` |
| `ARGUMENTS_INVALID` | options contradict or one is missing | `message` names it (`abandoned` needs `--reason`; `--run` or `--metrics`, not both) |
| `OUTPUT_EXISTS` | `checkout --out` would replace other content | another `--out`, or `--overwrite` |
| `TREE_LOCK_BUSY`, `TREE_PUBLISH_FAILED`, `REQUIREMENT_NOT_CREATED` | another process was in the way | try once more, then report it |
| `TREE_LOCK_UNAVAILABLE` | the disk has no file locks (a network share) | move the workspace to a local disk |
| `TREE_OBJECT_CORRUPT`, `TREE_OBJECT_MISSING` | a stored file is damaged or gone | `node verify`; continue from an intact node; tell the user |
| `TREE_VERSION_UNSUPPORTED` | a newer kit wrote this tree | upgrade the kit |
| `DESIGN_ID_INVALID`, `DESIGN_WORKSPACE_MISMATCH` | the host's settings for this conversation are unusable, or `--workspace` is another folder | leave `--workspace` out; else report, do not work around it |

`node verify` and `node reproduce` report what they find instead of refusing: `tools/node/check.md`.
