# Study costs and safe resume

Use `study budget` after a study stops, or pass external receipts alone. It reads existing files and never
launches a job. Read `docs/en/studies.md` for a sample CSV.

```bash
os-optics-kit study budget study --quota-core-min 30 --reserve-core-min 4
os-optics-kit study budget --receipt serial.csv --quota-exclusive-min 10
```

## Count work once

- `worker.core_min` counts one equivalent core-minute per minute the evaluator occupies a worker, including
  inner trials. Failures, retries and new kept runs cost time. A reused sample adds none. Queueing and startup
  are excluded. `legacy_run_times` counts older sample durations taken from the surviving records.
- Repeat `--receipt FILE` for external job JSON or serial CSV. Give `code,category,start,end,exit,wall_s,cpu_s`.
  Use ISO 8601 timestamps with offsets. A nonzero exit still costs time. One `native` job at a time
  (`ZOS` in older exports) contributes measured `wall_s` to `exclusive`. `wrapper` contributes nothing.
  `workflow` and metered `preparation` entries add independent process `cpu_s` to worker equivalents in `core`.
  Leave `end`, `wall_s`, `cpu_s` and `exit` empty while running.
- An external job's `code` identifies one input. Include its producer's lowercase SHA-256 `request_hash` over
  inputs and settings. Keep these fixed while increasing `attempt` from 1 on retries. Identical snapshots of
  an attempt count once. Supply the previous JSON for a retry with `previous_record_sha256` so the reader
  can verify its bytes. A CSV digest alone or missing attempt numbers leave the account incomplete.
  Conflicting receipts and overlapping native jobs are refused.
- Each account reports `booked_min`, `reserved_min`, their sum `accounted_min`, and the remaining quota if set.
  Use `--reserve-exclusive-min` for unspent exclusive minutes. Quotas are optional checks on a report.
  Exit 0 for a report, 1 over quota, 2 for outstanding jobs, missing predecessors or unmetered worker attempts,
  4 for bad input.

## Before resuming

- `study run study --resume` checks the request, evaluator, sample Project and saved Engine runs. Missing, unverified or
  mismatched runs are evaluated again. Session attachments have separate checks in `tools/study/session.md`.
- For an external job add `--check-resume CODE SHA256` to `study budget`. A missing or changed input hash
  is refused. A file digest on the receipt is insufficient. `WAIT` means the job is queued or running.
  `RETRY` means the last attempt failed. `CHECK_OUTPUTS` requires verifying saved results with their producer.
