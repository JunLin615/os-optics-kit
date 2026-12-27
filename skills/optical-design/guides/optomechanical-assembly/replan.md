# Replan the shared board

## Identify the limiting interface

```sh
os-optics catalog mechanical list --optic-diameter 25
os-optics catalog mechanical show SKU
os-optics assembly plan alternatives PLAN --instance ID --mount SKU
os-optics assembly plan alternatives PLAN --instance ID --fixations
os-optics assembly plan compose list --plan PLAN --instance ID
os-optics assembly plan compose list --plan PLAN --sku SKU
```

Replace 25 with the optic diameter in mm. Check the actual shape, thickness, seats, clamping area,
aperture, interfaces and adjustment ranges. A size match only shortlists a part. A composition-only
part needs its reviewed recipe. An empty fixture gives no loaded evidence.

For an existing support compare `alternatives` and each proposal's `ranges`. Save the permitted
proposal's `ops` array and use `os-optics assembly plan edit PLAN --ops OPS.json --expect-base DIGEST --require-check`.
Verify `result_digest`. Every base edit requires fresh listings and a new solve of all groups.

For a bare anchor use the actual `--instance`. Review `optic_dimensions`,
`rejected` and `diagnosis`. For an authorized fit study, try `--geometry-only` with that instance.
Only use `ASSUMED_CENTERING_SLEEVE` if permitted. Check wall thickness, overlap, clearance, support and rotation.
Keep `GEOMETRY_ONLY` outcomes out of installation and purchase claims.

## Solve together

Copy `board_sku` and `bindings.base_digest` to `board_sku` and `base_digest` of the request.
In `groups` use a unique `id` and `require_board: true` for each required support. In its `choices`
put the permitted alternatives copied from the returned `choice`. For each add only authorized
`requires` to `approve`. Exclude alternatives needing unavailable approvals. Bind the actual source
instance and every requested endpoint. Distinguish `RESELECT_SUPPORT` from `RESELECT_POST`.
Keep locks, reserved zero-based `occupied` holes and `obstacles_mm`. Omit optional `grid` to search
reachable holes. Preserve fixed ones. Enable `check_receivers` and `check_openings`.
A synthetic example follows. Use your returned recipe, ID and authorized actions.

```json
{"id":"panel","require_board":true,"choices":[{"recipe":"mounted","observation":"DETECT",
"approve":["REFERENCE_ASSEMBLY","SUBSTITUTE_POST","REFERENCE_CLAMP","PROJECT_SCREEN"]}]}
```

```sh
os-optics assembly plan compose solve --plan PLAN --request REQUEST --out SNAPSHOT
```

Read `search` or `error.details`. Follow `base_supports` to the blocking support and hole.
Try changing a free fixation, support, permitted stage or offset. Offer alternatives together.
Increase `order_budget` to try placing a blocked group earlier. Check `stop_reason`, `untested` and
`pending_orders`. `ATTEMPT_LIMIT` and `ORDER_LIMIT` leave work open. Even `EXHAUSTIVE` only covers
the submitted choices and tried orders.

## If a global move is allowed

```sh
os-optics assembly plan compose optimize --plan PLAN --request SEARCH --out NEW
```

Wrap the full request as `composition`. Give absolute `translation_mm` and `yaw_deg` per entry in
`frames`. Use `clear_fixations` only for movable holes and top-level `keep_fixations` for protected IDs.
For a single source clamp choice optionally set `align_source` with its `group` and permitted `radius_mm`.
Review `frame_budget`, per-frame `composition.budget` and `truncated` in the search record.
Verify the selected `NEW/plan` with `NEW/composition.json`. If a larger board is allowed, derive
a fresh plan and repeat the fit checks. Preserve unresolved requirements when no sampled layout works.
