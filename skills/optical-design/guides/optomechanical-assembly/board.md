# Select a board and place the design

## Find a larger board

```sh
os-optics catalog mechanical list --kind BREADBOARD --json
os-optics catalog mechanical show SKU
os-optics assembly plan show PLAN --items
os-optics assembly plan show PLAN --json
os-optics schema assembly-plan-ops
```

Compare `size_x_mm`, `size_y_mm`, `thread`, `pitch_mm` and `edge_offset_mm`. Use the selected
`opensci_sku`. `--max-board-size-mm X Y` only sets an upper bound during derivation. Raising it
can still select the same small board. Verify the actual board in every result.

`show PLAN --items` gives the selected `board`, current `content_digest`, supports and first hole
per fixation. For all holes read `items[].placement.fixation.board_holes` where present in
`show PLAN --json`. This revision also includes `frame` and `board_item_id`. Check offsets
from the board origin. Leave room for housing ends, fork shoulders, screw heads and receiver travel.

## Change board and frame in one edit

When a permitted board change would leave overhang or unreachable holes, apply `set_board` and
`set_frame` in one ordered array. `set_hardware` only changes ordinary support parts.
Save the array as OPS.json. Replace this synthetic board and frame with the chosen SKU and computed
values. This example puts the design origin at the centre of a 300 × 300 mm board, 125 mm above it.

```json
[
  {"op":"set_board","opensci_sku":"OS-MECH-TEST-BREADBOARD-300X300-M6G25"},
  {"op":"set_frame","translation_mm":[150,150,125],"yaw_deg":0}
]
```

Use the absolute design-to-board transform. The last translation component is the height of design
z = 0. Recheck all sources and endpoints after the same move. On `set_frame` put reserved zero-based
hole pairs in `occupied` and protected fixing holder or clamp IDs in `keep_fixations`. Existing stages,
independent reserved envelopes and multi-hole fixations can prevent reframing.

`set_board` refits the chains before `set_frame` runs. Thus `keep_fixations` preserves the holes
after that refit. Compare protected positions with the original plan on a trial copy first.
Repeat reserved holes in the composition request. The frame operation only reserves them for its own fit.

Replace DIGEST with the current plan's `content_digest`. Run each command separately.

```sh
os-optics assembly plan edit PLAN --ops OPS.json --expect-base DIGEST --require-check
os-optics assembly plan show PLAN --items
os-optics assembly plan check PLAN --run RUN --json
os-optics assembly plan compose list --plan PLAN
```

`--require-check` refuses new error or unknown findings. On refusal inspect `error.details` and
revise the candidate. A committed edit can still report `INCOMPLETE`. Check the revision, digest,
actual board, occupied holes, axis height and clearance before rebuilding the composition.

## Apply one support alternative

For `assembly plan alternatives` use the same edit command with the response's `base_digest`
as DIGEST. Write only the selected `accepted[i].ops` array to OPS.json. Compare the edit response's
`content_digest` with that proposal's `accepted[i].result_digest`. Investigate any mismatch before
continuing. Each proposal starts at the same revision. After any base edit, relist and solve all groups
with fresh bindings using `guides/optomechanical-assembly/replan.md`.
