# CI policy and budget

## Budget

Run Kit verification on demand. Keep CodeQL reporting active. No hosted result is required for a development merge.

## Exceptions

Release builds and case reproduction can use the recorded Engine and catalog. Keep these identities stable.

## Rules

Choose any useful checks, including none. An authorized Developer can merge their own focused PR
when Git can combine the branches. Resolve actual conflicts. A moving base alone requires no update,
review or rerun. Report known failures honestly. Fix new defects that prevent the requested result
and file useful follow-ups separately. Finish at the confirmed merge without waiting on CI.
External contributions retain maintainer review. Publication needs separate authorization.

## Where the broad checks run

Request a run in Actions by choosing a workflow and the branch to check. For example,
`gh workflow run ci.yml --ref my-branch` checks that ref once the workflow is available on
the default branch. The result is advisory. Use heavy suites for owner-requested inspections
and release qualification. Reuse relevant evidence and run focused examples locally as needed.

## Measure

Use available Actions timings when deciding what to optimize.

## Drift

[Earlier CI measurements and selection rules](https://github.com/JunLin615/os-optics-kit/blob/bb57f3daa711d876e8aac0e840d4b42bf45df3bd/docs/ci-policy.md) are available for reference.
