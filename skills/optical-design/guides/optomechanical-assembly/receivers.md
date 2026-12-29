# From an observation plane to a receiver

## During optical design

Keep a stable `observation_id` per measurement. Intermediate focus, pupil or polarization probes
usually use `absorbing: false`. An inserted screen intercepts light, so give that measurement a separate run.
For an absorbing endpoint use `absorbing: true` and define the active aperture, `aperture.center_offset_mm`,
pose and incident direction. An omitted aperture is infinite. Choose coverage by the measurement need,
independently of the housing and predicted spot.

Check `os-optics results monitor RUN OBS_ID` for the intended path and incident power.
Keep unknown losses explicit when a monitor returns `UNKNOWN`. For each branch
record the observation ID, function, active area, normal, intended receiver, focus travel and unknowns.
Leave room around the endpoint for its support. Preserve any `device_instance_id`. Absorption can also
mean exposure or disposal. For visual inspection choose a screen, for imaging a camera and for power
a sensor. If two devices share a point state when each is inserted. Stop here for an optical-only request.

## On the confirmed board

```sh
os-optics assembly plan compose list --plan PLAN --observation OBS_ID
```

For an unbound absorbing terminal hit, check `target` in board coordinates. The preview needs a finite
aperture and front incidence along local +Z. Review `recipes`, `rejected` and unloaded `adapters`.
Inspect a candidate with `os-optics catalog mechanical show SKU`.

- For a horizontal ray, take the screen choice tied to `observation`. Authorize `PROJECT_SCREEN` and
  other required actions only within scope. Use `spot_yz_mm` to position the spot on the panel while
  keeping the optical target fixed. Check the enclosing aperture circle, edge margin, clamp shadow,
  insertion and fixing hole. Try permitted changes of holder or post.
- For focus travel, use the key in `adapters` as `recipe`. Align the stage axis, pick a `yaw_deg` from
  its `facing_yaw_deg` and check four fixing `holes` and travel. An empty yaw list has no match. Set
  `"check_receivers":true` and `"stage_targets":{"readout":"OBS_ID"}`, substituting the stage group ID
  for `readout` and the observation's ID. First solve unloaded. Inspect
  `screening.detector_offsets.readout.target_uvn_mm` relative to the outer adapter face.
  A facing device needs `incident_uvn` equal to `[0,0,-1]` within tolerance. Keep loaded and unloaded
  trials separate.

If permitted, add `ASSUMED_RECEIVER` to the stage choice's `approve` and attach a `receiver`.
For target [0,0,17] mm and an assumed front-sensitive camera, a possible receiver is

```json
{"kind":"CAMERA","size_mm":[26,26,12],"active_size_mm":[8,8],"offset_uv_mm":[0,0],"spacer_mm":5}
```

Use the actual U,V offset and subtract the housing depth from N for the spacer. A negative gap calls
for a new placement. Check back contact or the offset bridge. Use `active_diameter_mm` for a round
active area. For a catalog screen use `kind` of `SCREEN` and `sku` instead of dimensions and authorize
`REPLACE_SCREEN_SUPPORT` for the changed fixture. Both attachments remain assumptions.

Re-solve the whole board with `guides/optomechanical-assembly/replan.md`. Check each entry in
`screening.receivers`. `UNASSIGNED` and `ADAPTER_ONLY` still lack a receiver. Review the device in
`DEVICE_BOUND` and the assumed fit in `RECEIVER_PREVIEW`. Report actual aperture coverage, window or
sensor recess, carrier stiffness, locks, load, travel and optical response only where verified.
