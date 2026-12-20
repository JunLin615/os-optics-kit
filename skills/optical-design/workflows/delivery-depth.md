---
name: delivery-depth
description: Choose how deep a design goes from the user's intent - their requirements, the assumptions the work needs and your own optional improvements kept apart; the lightest delivery that credibly meets the request; reassess, deepen only where needed, stop when the requested outcome is supported.
version: 0.1.0
command: none
requires: none
kind: workflow
---

# delivery-depth

## When to use

- At intake, before planning; again when the user changes direction, evidence shows a material risk, or a
  usable design is ready.

## When not to use

- Who organises the work (alone, a team) and how far you lead: `tools/mode.md`, `workflows/design-team.md`.
  Depth, mode and team are separate decisions.

## Inputs

**Intake.** Keep the user's request in their words. Separate (1) their explicit requirements, (2) the engineering
assumptions the work needs (input beam, aperture, material) and (3) your own optional improvements. Criteria you
propose with their leave are your assumptions: record each with its basis. Never weaken a requirement or redefine acceptance to
make a result pass.

**Choose the lightest delivery that credibly meets the request.** Examples for judgment, not checklists:

| Depth | Typical deliverable |
| --- | --- |
| L1 quick design | a feasible layout, key calculations, a usable Project |
| L2 standard design | focused alternatives, optimization, core metrics verified, relevant sensitivity, review where warranted |
| L3 engineering design | manufacturing constraints, tolerances, alignment compensation, fabrication outputs for the intended use |
| L4 research | broader exploration, deeper validation, iterative review of open questions or limits |

"As good as possible" with no production need is usually L2; a stated yield or production requirement calls
for the L3 checks it names (report which metrics were perturbed; the others stay unverified); "quick
feasibility" is L1; "explore the limits" is L4. A change of intent can raise or lower the depth.

**Tell the user** in one plain note what you will deliver and the key assumptions, without the labels.

**Before widening the work**, name the open question it settles: one that could change the design, the confidence
in a claim, or the user's next decision. Deepen only that part (for example the axial alignment of a sensitive
layout), say why in a line, then return to the scope. A non-blocking improvement becomes a next step.

**Stop** when the requested outcome is supported and the reviews that apply are done (`workflows/optical-review.md`
in a team): deliver. An unmet requirement of the user keeps the work going until it is met or shown out of
reach (then it is delivered as unresolved). Your own criteria and optimization do not hold up delivery: pursue
one only while it could change the design or the user's decision, else report it met or unmet.

## Outputs

- The delivery: the Project, its evidence (node or run ids), limitations, unresolved requirements named as
  such, and optional next steps (`workflows/design-tree.md`, step 8).

## Minimal example

```text
Request: 532 nm, 5x expander, "as good as possible", criteria left to me.
Note: "A two-lens Galilean expander, 2 mm in, 10 mm out; I will verify magnification, beam size, divergence and
wavefront. A yield study is a next step unless you need production numbers."
```

## Limits

- No limits on time, steps, tool calls, helpers or samples, and no new setting or gate: depth is judgment.
- Independent-review duties of a team (`workflows/design-team.md`) stay.

## Version

0.1.0: first version.
