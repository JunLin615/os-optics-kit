# Constraint sources and route selection

[Optimization](optimize.md) · English · [简体中文](../zh-CN/constraint-policy.md)

An optimization without `policy` uses the objectives and constraints in its spec. A standalone
[DFX check](dfx.md) has no effect on that optimization. Add `policy` to choose the terms for a route,
attach their sources and opt into specific DFX rules. The policy uses the [team ledger](design-team.md)
vocabulary. A source can cite a ledger ID or a named document. The Kit does not infer consent from the source.

## Choose a route

For example, use this object as `policy` in the [expander spec](../../cases/interop-optimization/studies/optimize-expander.json).
Both routes minimize divergence. Only the engineering route applies the additional ceiling in this example.

```json
{
  "route": "brief",
  "terms": {
    "divergence": {"origin": "user", "source": "L1", "layer": "final", "routes": ["brief", "engineering"]},
    "collimated": {"origin": "internal", "source": "L2", "layer": "proxy", "routes": ["engineering"]}
  }
}
```

If present, `terms` names every objective and constraint exactly once. Each declaration states its
`origin` (`user`, `external` or `internal`), `source`, `layer` (`final`, `proxy` or `diagnostic`) and
nonempty `routes`. The optimizer omits inactive and diagnostic terms from its requests and residuals.
Changing a cost, yield proxy or limit on another route cannot change the active objective. Omit
`terms` to keep all existing optimization terms. A proxy remains identified as such in the result.

## Choose the use of a DFX rule

This policy adds a read-only centre thickness measurement to a design with physical lenses. The
`process` selects the glass-molding limit. Ideal thin lenses have no measurable body.

```json
{
  "route": "brief",
  "dfx": {
    "profile": "public-screening",
    "process": "PRECISION_GLASS_MOLDING",
    "rules": {
      "FAB.CT.MIN": {
        "origin": "external", "source": "Process note 2", "layer": "diagnostic",
        "routes": ["brief"], "use": "diagnostic"
      }
    }
  }
}
```

`profile` defaults to the bundled public screening profile. Each profile and optional `overlays` entry
may name a bundled profile, a file or table directory relative to the spec, or an inline profile document.
Use decimal strings for exact limits. `lenses` optionally selects element IDs. The DFX checker supplies
the subjects, measurement units, scope, limits and original outcomes. The route uses only enabled,
applicable subjects. A failed comparison on any subject establishes a miss. A missing limit, an unresolved
bound, a manual review or no applicable reading leaves the rule unknown unless a miss is established.
A public screening value carries no supplier approval. Only an explicit decision use can turn a measured
advisory shortfall into a cost or rejection.

| `use` | Effect on this route |
| --- | --- |
| `diagnostic` (default) | Records evidence without changing order, feasibility or compensation. |
| `soft` | Adds the largest proved shortfall as a one-sided objective. An unknown measurement is flagged `skipped` and contributes no loss. |
| `hard` | Requires a nonnegative worst margin. An unknown measurement makes that candidate unavailable for selection. |
| `acceptance` | Checks the actual unit after compensation. Requires `layer: final`. Never enters a nominal optimization or a focus search. |

The diagnostic layer only permits diagnostic use. For a soft or hard rule, `scale` is positive and in the
metric's unit (mm for centre thickness). The soft `weight` is positive and dimensionless. Both default
to 1. The adapter uses the spec's aggregation. A bounded result uses the distance proved by the deciding
endpoint. Exact DFX comparison decides strict inequalities, including equality at the threshold.
A Project alone cannot supply tolerances or assembly plans that a rule requires.

To assess a unit in Python, call `load_policy(raw).evaluate_unit(project)` from
`os_optics_kit.constraint_policy` with the actual as-built or compensated Project. This entry accepts
inline or bundled layers by default. Its `outcome` is `PASS`, `FAIL`, `UNKNOWN` or null if no unit rule applies.

## Read the decision

- `spec.json` freezes the profile layers. `result.json` links each source, route and layer to the policy
  digest and selected evaluation index. Among feasible full evaluations, the lowest objective wins,
  with the earliest evaluation breaking ties. `history.jsonl` retains every evaluation, including
  `policy.checks` and the actual reasons in `policy.excluded_by`. Lagged probes are outside selection.
- `optimize --record-route` adds the decision and source references to an existing team route of the
  same name. `--workspace` can specify the workspace. This option leaves the route status unchanged.
- Parameterized design workflow scripts accept `--policy FILE`, or `run_workflow(..., policy=...)`.
  Here `terms` names all workflow target IDs. `workflow.json` preserves the original Engine outcomes.
  Each study with an explicit selection lists the samples whose selected targets and hard rules pass,
  ordered by weighted squared soft loss and then input order. Diagnostics alone add no ranking.
