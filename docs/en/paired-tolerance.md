# Comparing two designs on the same manufactured errors

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/paired-tolerance.md)

A count of passes can hide a loss. If two samples newly pass while one previously passing sample fails, the
net gain is one. A paired comparison shows all three IDs. A sample without a definite decision on both sides
stays in the population, outside the four definite transitions.

## Prepare the studies

Use the same built-in evaluator for both studies and retain the Engine identity of each completed result.
Match source models and poses, target definitions, compensation rules and computation budgets. The following
example uses two Projects with an element named L2 and a common target named spot_radius. Its only manufacturing
error is an axial translation of L2 in the element frame, uniformly distributed within ±0.05 mm. Save the
specification as `spec.json`.

```json
{
  "cohort": "holdout", "samples": 10, "targets": ["spot_radius"],
  "parameters": [{"name": "axial", "unit": "mm", "ops": [
    {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
     "translation_mm": [0, 0, "$value"]}
  ]}],
  "physical_groups": [{"id": "L2.z", "kind": "shared", "limit": 0.05,
    "distribution": {"kind": "uniform"}, "channels": {"value": ["axial"]}}]
}
```

For development, change the cohort to `development`, choose a fixed seed and omit the commitment options.
Once the designs are fixed, use the holdout spec above and declare every development seed. The first command
checks the Projects and freezes their order, the spec, sample count and decision rules. Creating the commitment
requires the Engine. Record its digest separately before running the studies. Substitute the returned seed and
digest. Keep all output directories distinct.

```bash
os-optics-kit compare left.json right.json --commit-holdout seal.json --holdout-spec spec.json --development-seed 7
os-optics-kit tolerance spec.json --base left.json --seed <SEED> --out A
os-optics-kit tolerance spec.json --base right.json --seed <SEED> --replay-samples A --out B
os-optics-kit compare A B --paired --commitment seal.json --commitment-sha256 <DIGEST> --out comparison
os-optics-kit export tolerance-report --tolerance A --pieces --commitment seal.json --commitment-sha256 <DIGEST> --out tables
```

The second design reuses the actual offsets, even if its nominal dimensions differ. The comparison and export
read the saved data without the Engine or NumPy. A changed limit, seed, unit, binding, target threshold,
request, command or inconsistent summary can invalidate the comparison. Keep the commitment file and original
results. A file can be created only once at the chosen path. The caller must retain the original digest,
declare all development seeds and keep holdout observations out of design selection.

Use a base Project and parameter `ops` for paired comparison and `--pieces` in either cohort. A Python
`build(values)` callback replaces those edits. Its ordinary study and reports remain available. A
successful `--verify-seed` confirms the draws alone and cannot establish how the callback applied them.

A holdout commitment checks the nominal light sources after each locked-focus condition's edits.
Comparison checks the actual sources on each as-built sample, after the condition edits and at the
final focus. A move in another lens's frame is valid when the resulting sources still match. A roll
of that lens can reverse a transverse move while leaving an axial move unchanged. Older measurements
without source digests qualify only when the condition has no edits and the focus control explicitly
selects non-source IDs. Otherwise repeat the study in a new directory with the original seed and spec.

Each grouped evaluation saves `result_binding_sha256` over the request, Project file, Engine identity,
observations, execution and compensation commands. Keep the original study files. For full runs, the manifest
and core input and output files are also checked. Older records with no binding report `STUDY_UNVERIFIED`
for paired comparison and per-piece exchange. Ordinary reports remain available. Reaggregation cannot issue
a new binding. These checks detect mixed files but cannot attest to an archive replaced in its entirety.

New grouped plans also bind the nominal result. On older plans its Project and input hashes are checked
without adding a binding. If a required binding is missing or inconsistent, aggregation stops before
writing the summary or table. Unexecuted requests remain visible as missing results. To recover,
repeat the original tolerance command with `--resume`. It reevaluates affected samples and reuses the
others. Work on a copy if you need to preserve the damaged files for investigation.

## Interpret the result

Read `primary` and `criteria.decision` in `compare.json`. A focus lock with requested assembly or policy checks
uses the joint decision. A purely optical lock uses the optical decision. A classic solve uses the compensated
decision, leaving unsolved pairs unresolved. Without compensation the comparison uses the as-built decision.

The tolerance report also shows a classic yield over all requested samples. It uses the compensated
decision for solved samples and the as-built decision for the rest. In `pieces.csv`, an unsolved sample
has an empty `compensated` field. For grouped studies the ordinary report checks both stage counts and
the fallback total against the sample rows in the summary. Paired comparison and `--pieces` recompute
them from the individual records. A mismatch stops the operation before files are written.

For a selective review, copy only reviewed rows from `compare.csv`. Preserve the physical and record digests.
Fill one or both review columns with PASS, FAIL or UNKNOWN. Add `--recheck review.csv` and change the output
directory. `diagnostic.mixed_counts` applies those entries to the original population for analysis and leaves
`primary` intact. This checks the identity of the reviewed records. The analyst must validate the evidence
behind each replacement.

The [per-piece exchange reference](../../skills/optical-design/tools/export/pieces.md) explains the sample and
surface numbering, local coordinates, commands, measurements and optional external wizard columns. A wizard
average uses its own criterion and never substitutes for joint acceptance.

To measure many finished designs under fixed conditions after a search has ended, use
[independent evaluation](independent-evaluation.md).
