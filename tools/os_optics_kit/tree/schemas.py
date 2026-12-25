"""The design tree's published JSON Schemas (draft 2020-12): ``tree`` (the VERSION document), ``node``, ``event``
and ``artifact``. ``os-optics-kit node schema NAME`` prints them; ``docs/design-tree/schemas/<name>.schema.json``
holds the same bytes plus a final LF. A consumer reads the store with these and no Kit import."""

from __future__ import annotations

import copy

from .. import workflow_common as wc

DRAFT = "https://json-schema.org/draft/2020-12/schema"
ID_BASE = "https://github.com/JunLin615/os-optics-kit/schemas/tree"
NAMES = ("node", "event", "artifact", "tree")

_HEX64 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_STRING_OR_NULL = {"type": ["string", "null"]}
_HEX64_OR_NULL = {"type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"}
_TIME = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
         "description": "UTC, %Y-%m-%dT%H:%M:%SZ (SOURCE_DATE_EPOCH when set)."}

_ARTIFACT_PROPERTIES = {
    "role": {"type": "string", "pattern": "^[a-z][a-z0-9_.-]{0,63}$",
             "description": "What the bytes are: run.manifest, run.record, run.result (run evidence), metrics (a "
                            "metrics file), resource (a Project's relative resource) or a caller's role; unknown "
                            "roles are kept."},
    "sha256": {**_HEX64, "description": "sha256 of the stored bytes."},
    "size": {"type": "integer", "minimum": 0, "description": "Size in bytes."},
    "ext": {"type": "string", "pattern": "^[a-z0-9]{1,16}$",
            "description": "Stored extension: the source file's lowercase suffix, else bin."},
    "name": {"type": "string", "description": "The source file's base name."},
}
_ARTIFACT_DESCRIPTION = (
    "One artifact reference of a node (identity.artifacts). The bytes are stored at "
    ".os-optics/artifacts/<sha256[:2]>/<sha256>.<ext> (content-addressed, immutable); a reader checks sha256 and size.")

_TREE = {
    "$schema": DRAFT, "$id": f"{ID_BASE}/tree-v1.json", "title": "os-optics-kit design tree VERSION",
    "description": "The .os-optics/VERSION document of a design-tree store (compact JSON and LF). A reader refuses "
                   "another schema_version.",
    "type": "object", "required": ["schema", "schema_version"],
    "properties": {"schema": {"const": "os-optics-kit.tree"}, "schema_version": {"const": 1}},
    "additionalProperties": False,
}

_ARTIFACT = {
    "$schema": DRAFT, "$id": f"{ID_BASE}/artifact-v1.json", "title": "os-optics-kit design-tree artifact reference",
    "description": _ARTIFACT_DESCRIPTION, "type": "object", "required": ["role", "sha256", "size", "ext", "name"],
    "properties": _ARTIFACT_PROPERTIES, "additionalProperties": False,
}

_METRIC_ITEM = {
    "type": "object", "description": "One metric (a target of a run, or an entry of a metrics file); more members "
                                     "may be added by later versions.",
    "required": ["id", "metric", "value", "unit", "bounds", "value_kind", "value_basis", "status", "assessment"],
    "properties": {
        "id": {"type": "string", "description": "Target id (run) or metric id (metrics file)."},
        "metric": _STRING_OR_NULL, "value": {"type": ["number", "null"]}, "unit": _STRING_OR_NULL,
        "bounds": {"type": ["object", "null"]},
        "value_kind": {**_STRING_OR_NULL, "description": "EXACT, BOUNDED, QUANTITY_UNKNOWN, OUTSIDE_MODEL, UNDECIDED "
                                                         "or NO_VALUE for run metrics; as supplied for a file."},
        "value_basis": {"description": "As supplied (any JSON), or null."},
        "status": _STRING_OR_NULL,
        "assessment": {**_STRING_OR_NULL, "description": "MET, UNMET, INDETERMINATE or NOT_APPLICABLE for run "
                                                         "metrics."},
    },
    "additionalProperties": True,
}

_NODE = {
    "$schema": DRAFT, "$id": f"{ID_BASE}/node-v1.json", "title": "os-optics-kit design-tree node",
    "description": "An immutable node: .os-optics/nodes/<node_id>.json. node_id is the sha256 of the canonical JSON "
                   "(sorted keys, no whitespace, ASCII) of identity; recorded is outside the identity. The Project is "
                   "stored at .os-optics/objects/<hash[:2]>/<hash>.json (canonical Project bytes; sha256 and size "
                   "as identity.project states).",
    "type": "object", "required": ["schema", "schema_version", "node_id", "identity", "recorded"],
    "properties": {
        "schema": {"const": "os-optics-kit.tree.node"},
        "schema_version": {"const": 1},
        "node_id": _HEX64,
        "identity": {
            "type": "object",
            "required": ["parents", "project", "edit", "metrics", "engine", "catalog", "artifacts", "resources"],
            "properties": {
                "parents": {"type": "array", "items": _HEX64, "description": "Parent node ids in the order given; "
                                                                             "[] for a root."},
                "project": {"type": "object", "required": ["hash", "sha256", "size"],
                            "properties": {"hash": {**_HEX64, "description": "The Project's osc1 content hash."},
                                           "sha256": {**_HEX64, "description": "sha256 of the object bytes."},
                                           "size": {"type": "integer", "minimum": 0}},
                            "additionalProperties": False},
                "prescription": {
                    "type": "object", "required": ["sha256", "architecture", "parents"],
                    "description": "Original bytes archived as a prescription artifact. The label and physical "
                                   "parents are declarations independent of the Project edit history.",
                    "properties": {"sha256": _HEX64, "architecture": _STRING_OR_NULL,
                                   "parents": {"type": "array", "items": _HEX64, "uniqueItems": True}},
                    "additionalProperties": False},
                "edit": {"type": "object", "required": ["message", "base", "changes"],
                         "description": "The change from the first parent's Project (values are recomputed by "
                                        "'node diff').",
                         "properties": {
                             "message": _STRING_OR_NULL, "base": _HEX64_OR_NULL,
                             "changes": {"type": "array", "items": {
                                 "type": "object", "required": ["pointer", "path", "change"],
                                 "properties": {"pointer": {"type": "string", "description": "RFC 6901 pointer."},
                                                "path": {"type": "string"},
                                                "change": {"enum": ["added", "removed", "moved", None]}},
                                 "additionalProperties": False}}},
                         "additionalProperties": False},
                "metrics": {"anyOf": [{"type": "null"}, {
                    "type": "object", "required": ["items", "provenance"],
                    "properties": {
                        "items": {"type": "array", "items": _METRIC_ITEM, "description": "Sorted by id."},
                        "provenance": {
                            "type": "object",
                            "required": ["source", "project_hash", "engine_input_hash", "engine_build_id",
                                         "engine_version", "catalog_version", "result_hash", "freshness", "evidence"],
                            "properties": {
                                "source": {"enum": ["run", "file"]},
                                "project_hash": {**_HEX64, "description": "osc1 of the Project the metrics were "
                                                                          "computed for."},
                                "engine_input_hash": _STRING_OR_NULL, "engine_build_id": _STRING_OR_NULL,
                                "engine_version": _STRING_OR_NULL, "catalog_version": _STRING_OR_NULL,
                                "result_hash": _STRING_OR_NULL, "freshness": {"const": "CURRENT"},
                                "evidence": {"type": "array", "items": _HEX64,
                                             "description": "sha256 of the archived evidence artifacts (archived bytes; "
                                                            "the other hashes are the run's identity)."}},
                            "additionalProperties": False}},
                    "additionalProperties": False}]},
                "engine": {"type": "object", "required": ["version", "build_id"],
                           "properties": {"version": _STRING_OR_NULL, "build_id": _STRING_OR_NULL},
                           "additionalProperties": False},
                "catalog": {"type": "object", "required": ["pinned_version", "active_version", "active_sha256"],
                            "properties": {"pinned_version": _STRING_OR_NULL, "active_version": _STRING_OR_NULL,
                                           "active_sha256": _STRING_OR_NULL},
                            "additionalProperties": False},
                "artifacts": {"type": "array", "items": {"$ref": "#/$defs/artifact"},
                              "description": "Sorted by (role, sha256, name)."},
                "resources": {"type": "array", "description": "Relative files the Project names (sorted by path); "
                                                              "each is also an artifact with role resource.",
                              "items": {"type": "object", "required": ["path", "sha256", "size", "kind", "pointer"],
                                        "properties": {"path": {"type": "string"}, "sha256": _HEX64,
                                                       "size": {"type": "integer", "minimum": 0},
                                                       "kind": {"type": "string"}, "pointer": {"type": "string"}},
                                        "additionalProperties": False}},
            },
            "additionalProperties": False,
        },
        "recorded": {"type": "object", "required": ["t", "host", "pid", "kit_version"],
                     "description": "When and where the node was first written (outside the identity; null host "
                                    "and pid under SOURCE_DATE_EPOCH).",
                     "properties": {"t": _TIME, "host": _STRING_OR_NULL, "pid": {"type": ["integer", "null"]},
                                    "kit_version": {"type": "string"}},
                     "additionalProperties": False},
    },
    "additionalProperties": False,
    "$defs": {"artifact": {"type": "object", "description": _ARTIFACT_DESCRIPTION,
                           "required": ["role", "sha256", "size", "ext", "name"], "properties": _ARTIFACT_PROPERTIES,
                           "additionalProperties": False}},
}


def _when(kind: str, required: list[str], properties: dict) -> dict:
    return {"if": {"required": ["type"], "properties": {"type": {"const": kind}}},
            "then": {"required": required, "properties": properties}}


_MOVED_PROJECT = {**_HEX64, "description": "Project hash of node_id; absent in events of earlier kits."}
_EVENT = {
    "$schema": DRAFT, "$id": f"{ID_BASE}/event-v1.json", "title": "os-optics-kit design-tree event",
    "description": "One line of .os-optics/events.jsonl or a rotated segment events/<first seq:020d>.jsonl "
                   "(compact JSON, sorted keys, LF). seq is gap-free from 1 across segments in name order. A reader "
                   "skips types it does not know and an unfinished last line. commit: a branch moved to a new "
                   "commit; ref: a branch set to a node; head: HEAD moved; gc: unreachable data removed; ui.layout: a "
                   "presentation hint for a workbench that shows the conversation (docked, floating or minimized); it "
                   "changes no ref and a reader may ignore it.",
    "type": "object", "required": ["schema", "v", "seq", "t", "type"],
    "properties": {"schema": {"const": "os-optics-kit.tree.event"}, "v": {"const": 1},
                   "seq": {"type": "integer", "minimum": 1}, "t": _TIME, "type": {"type": "string"}},
    "allOf": [
        _when("commit", ["branch", "old", "new", "node_id", "parents", "project_hash", "summary", "changes"],
              {"branch": {"type": "string"}, "old": _HEX64_OR_NULL, "new": _HEX64, "node_id": _HEX64,
               "parents": {"type": "array", "items": _HEX64}, "project_hash": _HEX64,
               "summary": {**_STRING_OR_NULL, "description": "First line of the message, at most 200 characters."},
               "changes": {"type": "integer", "minimum": 0}}),
        _when("ref", ["branch", "old", "new", "node_id"],
              {"branch": {"type": "string"}, "old": _HEX64_OR_NULL, "new": _HEX64, "node_id": _HEX64,
               "project_hash": _MOVED_PROJECT}),
        _when("head", ["old", "new", "node_id"],
              {"old": {**_STRING_OR_NULL, "description": "Raw HEAD value: 'ref: refs/heads/<branch>' or a node id."},
               "new": {"type": "string"}, "node_id": _HEX64, "project_hash": _MOVED_PROJECT}),
        _when("gc", ["removed", "grace_s"],
              {"removed": {"type": "object", "required": ["nodes", "objects", "artifacts", "tmp"],
                           "properties": {key: {"type": "integer", "minimum": 0}
                                          for key in ("nodes", "objects", "artifacts", "tmp")}},
               "grace_s": {"type": "number", "minimum": 0}}),
        _when("ui.layout", ["chat_mode"],
              {"chat_mode": {"enum": ["docked", "floating", "minimized"]},
               "reason": {**_STRING_OR_NULL, "description": "Why the layout changes, at most 200 characters."}}),
    ],
    "additionalProperties": True,
}

_SCHEMAS = {"node": _NODE, "event": _EVENT, "artifact": _ARTIFACT, "tree": _TREE}


def schema(name: str) -> dict:
    """A deep copy of the JSON Schema ``name`` (``NAMES``)."""
    if name not in _SCHEMAS:
        raise wc.WorkflowError("SCHEMA_UNKNOWN", f"no schema {name!r}; one of {', '.join(NAMES)}", name=name,
                               names=list(NAMES))
    return copy.deepcopy(_SCHEMAS[name])
