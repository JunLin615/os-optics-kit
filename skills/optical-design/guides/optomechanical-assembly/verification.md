# Verify the saved bench

## Reopen the actual pair

```sh
os-optics assembly plan check PLAN --run RUN --json
os-optics assembly plan compose reopen SNAPSHOT --plan PLAN
os-optics view PLAN --composition SNAPSHOT --fetch-display
```

For the base alone skip reopen and omit `--composition SNAPSHOT`. After optimization use `NEW/plan`
and `NEW/composition.json` together. Retain the matching catalog and run. Check the base status and
the composition independently. A successful command can return a partial plan or a scoped preview.

1. Compare each optical SKU, axis, relative pose, source and focal plane after one shared rigid transform.
   Recheck the actual board SKU, size, thread, pitch, origin and every occupied hole. Record zero-based
   indices and owners. For a slotted fork compare the fastener centre to the hole and its range in the slot.
2. Follow every load through its mount, post, holder and fixation or stage. Inspect contact and retention,
   stud engagement, `post_fit`, insertion, travel direction and the required mode of adjustment. Identify
   anchored optics, virtual loads, empty fixtures, user parts and assumed dimensions explicitly.
3. Check each group's `scope`. Read `screening.risks`, `screening.unverified` and, where present,
   `screening.receivers` and `screening.refinements`. Identify the colliding pair. A coarse envelope may
   include a through-hole. Seek a supported refinement or move the part. Preserve unresolved overlap. Report applied
   `part_settings` allowances and residual margins, without silently loosening limits.
4. Inspect `screening.openings[].scope` and `groups.<id>.receiver.basis` where present. An empty
   openings array reports no aperture checks. `screening.chief_axes` is optional. It maps branches to
   traced paths only when all routes match. `CURRENT` alone cannot establish that match. For
   `NOMINAL_AXIS_ONLY` check the run binding, then relist and solve after any revision.
   `RUN_CHIEF_AXIS_ONLY` covers just the traced axis. Report beam edges, oblique passage and motion separately.
   For solid checks with OS Mech see `tools/mechanical.md`.

## Review the Viewer and deliver

`catalog sync` can supply a display index. Omit `--fetch-display` offline. It requests matching assets.
Inspect the source and fidelity of each visible part in Realistic mode. Count detailed CAD coverage by
distinct mechanical SKU and by placed units. Report parametric meshes, simplified fallback and unavailable
assets separately. Check the service, catalog versions and digests if coverage is unexpectedly low.
The standalone `compose solve --html` preview omits detailed fetches. For an offline export add
`--write-html assembly.html` to the Viewer command. Embedding assets requires export permission,
so check the exported file's coverage separately from the live view.

Use Engineering mode for diagnostics. Use the interactive Viewer for per-component finishes and Save PNG
for its rendered appearance. Software snapshots can look different. Materials may be estimates.
Display fidelity changes no collision or optical result.

Deliver the plan, composition, request, hole table, views, checks and reconciled design BOM. Count each
physical item once and exclude replaced supports. Report mounted, only positioned, assumed, missing and
untested functions per branch. Preserve `INCOMPLETE` and qualify any `PASS` by its scope. Name the
smallest remaining measurement or change for each gap. Static screening leaves physical fit, tightening,
stiffness and full travel for separate validation.
