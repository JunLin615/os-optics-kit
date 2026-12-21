---
name: delivery-depth
description: Choose how deep a design goes from the user's intent - their requirements, the assumptions the work needs and your own optional improvements kept apart; the lightest credible delivery; deepen only where needed; stop when the requested outcome is supported.
version: 0.2.0
command: none
requires: none
kind: workflow
---

# delivery-depth

## When to use

- At intake, before planning; again when the user changes direction, evidence shows a material risk, or a
  usable design is ready.

## When not to use

- Who does the work and how far you lead: `tools/mode.md`, `workflows/design-team.md`.

## Inputs

**Intake.** Keep the user's request in their words. Separate (1) their explicit requirements, (2) the engineering
assumptions the work needs (input beam, aperture) and (3) your own optional improvements. Criteria you
propose with their leave are your assumptions: fix each, with its basis, before you judge results. Never weaken a
requirement or redefine acceptance to make a result pass; a criterion of yours you revise, report with its old
value, new value and reason.

**Choose the lightest delivery that credibly meets the request.** Examples, not checklists:

| Depth | Typical deliverable |
| --- | --- |
| L1 quick design | a feasible layout, key calculations, a usable Project |
| L2 standard design | focused alternatives, optimization, core metrics verified, relevant sensitivity, review where warranted |
| L3 engineering design | manufacturing constraints, tolerances, alignment compensation, fabrication outputs |
| L4 research | broader exploration, deeper validation, iterative review of open questions or limits |

"As good as possible" with no production need is usually L2; a stated yield or production requirement calls
for the L3 checks it names (report which metrics were perturbed; the others stay unverified); "quick
feasibility" is L1; "explore the limits" is L4. A change of intent can raise or lower the depth.

**Tell the user**, as you record them, in a plain note: what you will deliver, the criteria you propose and the
key assumptions, without the labels.

**Before widening the work**, name the open question it settles: one that could change the design, the confidence
in a claim, or the user's next decision. Deepen only that part, say why in a line, then return to the scope. A
non-blocking improvement, a stretch target or an extra format becomes a next step; it never changes what is
delivered without the user's word.

**Stop** when the requested outcome is supported and the reviews that apply are done (`workflows/optical-review.md`
in a team): deliver. An unmet requirement of the user keeps the work going until it is met or shown out of
reach (then it is delivered as unresolved). Your own criteria and optimization do not hold up delivery: pursue
one only while it could change the design or the user's decision, else report it met or unmet.

## Outputs

- The Project, its evidence (node or run ids), limitations, unresolved requirements, the criteria you revised,
  what each review covered, and optional next steps (`workflows/design-tree.md`, step 8).

## Minimal example

```text
Request: 532 nm, 5x expander, "as good as possible", criteria left to me.
Note: "A two-lens Galilean expander, 2 mm in, 10 mm out; I will verify magnification, beam size, divergence and
wavefront. A yield study is a next step unless you need production numbers."
```

## Limits

- No time, step or sample limits, no gate: depth is judgment. Team review duties stay.

## Version

0.2.0: own criteria fixed before results.
