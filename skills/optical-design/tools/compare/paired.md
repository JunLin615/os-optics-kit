# Comparing physical tolerance samples

Use `compare LEFT RIGHT --paired --out CMP` with two grouped tolerance studies. The reference is LEFT.
The default cohort is `development`. An independent test uses the following steps.

1. Finalize both Projects and one common tolerance spec with `physical_groups`, `samples` and
   `"cohort": "holdout"`. Omit `seed`. Declare each development seed with a separate `--development-seed`.
2. Freeze the inputs. The Engine checks the Projects and the kit compares group definitions and acceptance
   rules before it creates a new file and issues one seed. Keep the printed `commitment_sha256` independently.
3. Substitute the printed integer and digest below. Draw once in A. Replay A's saved errors in a fresh B directory.

```
os-optics-kit compare left.json right.json --commit-holdout seal.json --holdout-spec spec.json --development-seed 7
os-optics-kit tolerance spec.json --base left.json --seed <SEED> --out A
os-optics-kit tolerance spec.json --base right.json --seed <SEED> --replay-samples A --out B
os-optics-kit compare A B --paired --commitment seal.json --commitment-sha256 <DIGEST> --out CMP
```

The read-only comparison checks physical groups, units, limits, cohort, seed, sampler, standard and realized
errors, plan, requests, saved readings, outcome columns and sample IDs. The source models and poses, selected and compensation targets,
computation budget, built-in evaluator, Engine, catalog and compensation rules must agree. Manufacturing errors
and compensators may not edit targets or budgets. Exact target decisions must match the
recorded readings and limits. Local errors may follow their element to a new nominal position.
The file records this difference. Preserve the original commitment and study directories. Anyone with write
access can replace files, so check the digest against the separately saved value. The tool cannot detect a
development seed that the caller omitted. Keep all original Project files and recorded runs. Missing execution-time
result bindings give STUDY_UNVERIFIED. Reaggregation cannot issue a new binding.

`primary` counts same pass, gain, loss and same fail, with a separate unknown count. The selected decision is
joint for a lock with mechanical or policy checks, optical for other locks, compensated for a classic solve
(unknown when unsolved), and as built without compensation. `compare.json` contains gain and loss IDs.
`compare.csv` binds each pair to the physical vector and both saved records.

For a boundary review, copy only the rows you reviewed, preserve their identity columns, fill `review_left`
and/or `review_right` with PASS, FAIL or UNKNOWN and repeat the comparison with `--recheck review.csv` and a
new output directory. An empty side retains its original result. The diagnostic mixed counts never replace the
primary test. The reviewer remains responsible for matching the original focus and reviewing the raw readings.

See `tools/export/pieces.md` for exchanging perturbations, commands and component readings.
