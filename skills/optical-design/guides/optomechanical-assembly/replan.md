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

Replace 25 with the optic diameter in mm. Check shape, thickness, seats, clamping area,
aperture, interfaces and adjustment ranges. A diameter match only shortlists a part.
Use reviewed recipes for composition-only parts. Empty fixtures give no loaded evidence.

For ordinary supports compare `alternatives` and each proposal's `ranges`. Follow
`guides/optomechanical-assembly/board.md` to change boards or apply `accepted[i].ops`.
Verify the edit's `content_digest` against `accepted[i].result_digest`.

For a bare anchor use `--instance`. Review `optic_dimensions` and each rejection's `diagnosis`.
For a permitted fit study try `--geometry-only`. Approve `GEOMETRY_ONLY` and any
`ASSUMED_CENTERING_SLEEVE` only if authorized. Check wall thickness, overlap, clearance,
support and rotation. Exclude these trials from installation and purchase claims.

## Solve together

Save a full request as REQUEST. Replace the example values with `board_sku` from an instance
or observation listing (or `board` from `show PLAN --items`), `bindings.base_digest` from
`compose list`, and actual choices and IDs. For each required support use a unique group ID
and `require_board: true`. Copy each offered `choice`, adding its `requires` to `approve`
only if all are authorized. Distinguish `RESELECT_SUPPORT` from `RESELECT_POST`.
Bind the source `instance` and all required endpoints. Preserve locks, fixed holes, zero-based
`occupied` reservations and `obstacles_mm`. Omit optional `grid` to search reachable holes.
Declare each required screen or stage receiver explicitly. `check_receivers` also lists unassigned endpoints.

```json
{"board_sku":"OS-MECH-TEST-BREADBOARD-300X300-M6G25","base_digest":"DIGEST",
 "check_receivers":true,"check_openings":true,
 "groups":[{"id":"panel","require_board":true,"choices":[{"recipe":"mounted","observation":"T",
 "approve":["REFERENCE_ASSEMBLY","SUBSTITUTE_POST","REFERENCE_CLAMP","PROJECT_SCREEN"]}]}]}
```

```sh
os-optics assembly plan compose solve --plan PLAN --request REQUEST --out SNAPSHOT
```

Read `search` or `error.details`. Check `error.diagnosis.base_supports` for blocking supports and holes.
Try permitted changes to free fixations, supports, stages or offsets. Offer alternatives together.
Increase `order_budget` to try blocked groups earlier. Orders share `budget`. Check `stop_reason`,
`untested` and any `pending_orders`. `ATTEMPT_LIMIT` and `ORDER_LIMIT` leave work open.
`EXHAUSTIVE` covers only submitted choices and tried orders.

## If a global move is allowed

```sh
os-optics assembly plan compose optimize --plan PLAN --request SEARCH --out NEW
```

Wrap the full request as `composition`. Locks do not carry over. Give absolute `translation_mm` and
`yaw_deg` per entry in `frames`. Use `clear_fixations` for holes to free and top-level `keep_fixations`
for protected IDs. For one source clamp choice optionally set `align_source` with its `group` and
permitted `radius_mm`. Check `frame_budget`, per-frame `composition.budget` and `truncated`.
Verify `NEW/plan` with `NEW/composition.json`. Report unresolved requirements.
