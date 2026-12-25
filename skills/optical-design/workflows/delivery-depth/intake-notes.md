# delivery-depth: intake notes and delivery notes

Read this page before you write the note to the user (`workflows/delivery-depth.md`). The examples show the shape: what
will be delivered, the numbers you propose marked as yours, the assumptions that decide the result, what is left out.
Send it before the first result is judged. Use the user's language and their words; the numbers here are examples.

## A production request

Request: "532 nm, 5x expander for a small batch, at least 90 % yield."

> You asked for 5x at 532 nm and at least 90 % yield. I will deliver a two-lens design, its tolerance table and the
> simulated yield. My proposals, please correct them: input beam 2 mm in diameter, clear aperture 12 mm. A unit counts
> as good when the magnification is within 2 % and the wavefront error is at most 0.07 waves RMS. I vary radii,
> thicknesses, spacing, decentre and tilt, with one focus adjustment per unit. Coating errors are not in the yield.

## A compact handheld design

Request: "The shortest 10x expander you can, it goes into a handheld device."

> Short is what counts, so I minimise the length from the first to the last glass surface at 10x. You gave no beam or
> quality: I assume 635 nm, a 1 mm input beam and at most 0.1 waves RMS. A shorter design is more sensitive to spacing,
> so I also show what 0.02 mm of spacing error does. A housing, drawings and a yield study are not included; tell me if
> you want one.

## The request grows on the way

After a quick feasibility answer: "Good, this goes into production."

> That changes the job: the quick layout becomes a design to manufacture. The lenses and your 1 mm spot stay. New are
> tolerances, assembly adjustment and drawings. I propose 95 % yield as a planning number; it is mine, not a limit for
> acceptance until you say so. The earlier result was the nominal design only and says nothing about yield.

## At delivery

One line per criterion that is not the one you announced, with the result under the original:

> Spot radius: I proposed at most 20 um and now judge at most 30 um, because the shorter length you asked for costs
> spot size. The design has 26 um: it misses the original limit.

A missed criterion of yours, and an extra nobody asked for:

> Not reached: my planning number of 95 % yield, it is 88 %. A focus adjustment at assembly would raise it to 96 %. It
> adds a moving part, so it is your decision.
> If you want to order the lenses, I can make drawings and STEP files next.
