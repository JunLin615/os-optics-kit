# Tolerance report

Tolerance study: 10 samples, seed 7, base Project hash `aaaaaaaaaaaaaaaa`, summary SHA-256 `3a3eedcebc2f7f9c`.
Sensitivity study: base Project hash `aaaaaaaaaaaaaaaa`, summary SHA-256 `4a39ac31ff5816c0`.
Project: study nominal sample, SHA-256 `a2f1710b629c62a9`.
Status: DEGRADED (EXACT 3, DEGRADED 23, REFUSED 0); every entry is in loss-log.json.

## Parameters

| parameter | unit | nominal | distribution | tolerance | element | surface | field | binding |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R2 | mm | -50 | uniform(-0.1, 0.1) mm | 0.1 | L1 | S2 | R | inferred |
| L1_decentre_x | um | 0 | uniform(-40, 40) um | 40 | L1 | - | decentre_x | inferred |
| pair_shift | mm | 0 | normal(mean_offset 0, sigma 0.01) mm, bounds [-0.03, 0.03] (+-3 sigma) | 0.03 | - | - | - | PARAM_UNBOUND: the transform does not select one element by id |

## Budget: spot [mm]

RSS total: 0.05 mm (not every parameter has a contribution). Margin: 0.03 mm (nominal 0.02, bounds n/a to 0.05); RSS / margin: 1.66667. Inverse tolerances use share 0.5 (equal split 1/N).

The budget is uncompensated: its RSS total and inverse tolerances leave out the study's compensators. Compare it with the as-built yield, not with the compensated one.

| parameter | tolerance | sensitivity | sensitivity unit | contribution | RSS share | inverse tolerance | flags | note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R2 | 0.1 mm | 0.3 | mm/mm | 0.03 | 0.36 | 0.0707107 | ONE_SIDED | - |
| L1_decentre_x | 40 um | -1 | mm/mm | 0.04 | 0.64 | 21.2132 | - | - |
| pair_shift | 0.03 mm | n/a | - | n/a | n/a | n/a | - | the sensitivity study has no parameter of this name |

## Monte Carlo yield

| yield | PASS | samples | fraction | Wilson 95 % low | Wilson 95 % high |
| --- | --- | --- | --- | --- | --- |
| as built | 8 | 10 | 0.8 | 0.490162 | 0.943318 |
| as built, PASS + FAIL only | 8 | 9 | 0.888889 | 0.565 | 0.980109 |
| compensated | 9 | 10 | 0.9 | 0.59585 | 0.982124 |

## Compensators

Solve states: SOLVED 9, FAILED 1, NOT_EVALUATED 0 of 10; failures: BOUNDS_HIT 1.

| compensator | unit | bounds | solver tolerance | element | surface | field | solved | offset min | offset max | max abs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| refocus | mm | -1 to 1 | 0.001 | image | - | axial | 9 | -0.2 | 0.3 | 0.3 |

## Not simulated

| element | surface | field | reason | detail |
| --- | --- | --- | --- | --- |
| parameter:L2_tilt | - | - | NOT_IN_STUDY | the sensitivity study perturbs this parameter; the tolerance study does not sample it |
| L1 | S1 | R | NOT_IN_STUDY | no parameter perturbs this radius |
| L1 | S1 | form | ENGINE_CANNOT_SIMULATE | the model is IDEAL_SURFACE_FIGURE: form error and irregularity are not modelled |
| L1 | S2 | vertex_z | NOT_IN_STUDY | no parameter perturbs this vertex position (the thickness or gap before it) |
| L1 | S2 | form | ENGINE_CANNOT_SIMULATE | the model is IDEAL_SURFACE_FIGURE: form error and irregularity are not modelled |
| L1 | - | decentre_y | NOT_IN_STUDY | no parameter perturbs the element's decentre_y |
| L1 | - | tilt_x | NOT_IN_STUDY | no parameter perturbs the element's tilt_x |
| L1 | - | tilt_y | NOT_IN_STUDY | no parameter perturbs the element's tilt_y |
| L1 | - | axial | NOT_IN_STUDY | no parameter perturbs the element's axial |
| L1 | - | index_grade | NOT_IN_STUDY | no parameter perturbs the refractive index of N-BK7 |
| L1 | - | abbe_grade | NOT_IN_STUDY | no parameter perturbs the Abbe number of N-BK7 |
| L1 | - | homogeneity | ENGINE_CANNOT_SIMULATE | the Engine models N-BK7 as homogeneous: index inhomogeneity is not modelled |
| L2 | - | decentre_x | NOT_IN_STUDY | no parameter perturbs the element's decentre_x |
| L2 | - | decentre_y | NOT_IN_STUDY | no parameter perturbs the element's decentre_y |
| L2 | - | tilt_x | NOT_IN_STUDY | no parameter perturbs the element's tilt_x |
| L2 | - | tilt_y | NOT_IN_STUDY | no parameter perturbs the element's tilt_y |
| L2 | - | axial | NOT_IN_STUDY | no parameter perturbs the element's axial |
| L2 | - | surface_figure | ENGINE_CANNOT_SIMULATE | the Engine traces the nominal surface: form error and irregularity are not modelled |

## Definitions

- tolerance: max(|low|, |high|) of the offset bounds of the parameter's distribution, in its unit: the largest offset from nominal a sample can take (a for uniform(-a, a), k sigma for a normal truncated at +-k sigma).
- sensitivity: the sensitivity study's primary derivative of the target with respect to the parameter at nominal, in the target unit per the sensitivity parameter's unit; never estimated here, and not used when it differences non-exact target values (a study run with value_use reported).
- second_difference: the sensitivity study's second difference of the target, for a parameter flagged NEAR_EXTREMUM (a decentre or tilt of a centred lens, for example); null for any other.
- contribution: |sensitivity x tolerance| (tolerance converted to the sensitivity parameter's unit): the first-order change of the target with the parameter at its tolerance, in the target unit; with a second_difference, |second_difference| x tolerance^2 / 2 is added.
- rss_total: sqrt(sum of contribution^2) over the parameters that have a contribution.
- rss_share: contribution^2 / sum of contribution^2: the parameter's fraction of the squared RSS total.
- margin: the distance from the target's nominal value to its nearest bound (bounds of the nominal sample), in the target unit; only an EXACT nominal value (the kit's exact value contract on the nominal sample record) gives a margin: a BOUNDED, QUANTITY_UNKNOWN, OUTSIDE_MODEL, UNDECIDED or NO_VALUE one gives none, and nominal_value_kind says which (UNVERIFIED: the record is missing and summary.json's copy, which lacks the applicability codes, cannot show the value is exact).
- margin_used: rss_total / margin; null without a margin.
- inverse_tolerance: the tolerance, in the parameter's unit, at which the parameter alone uses the fraction share of the squared margin: its contribution is then sqrt(share) x margin, so without a second_difference it is sqrt(share) x margin / |sensitivity|; share is 1/N for the N parameters with a contribution, or --share; null without a margin and for a contribution below 1e-9 of the margin.
- yield: PASS samples / samples, from the tolerance study's counts (a sample passes when every selected target passes); compensated: the compensated outcome of a solved sample, the as-built outcome of any other.
- wilson_95: Wilson score interval of passes/n: (p + z^2/(2n) +- z sqrt(p(1 - p)/n + z^2/(4n^2))) / (1 + z^2/n), p = passes/n, z = 1.959963984540054, clipped to [0, 1].
