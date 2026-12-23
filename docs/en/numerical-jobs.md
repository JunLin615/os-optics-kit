# Run numerical jobs under one CPU budget

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/numerical-jobs.md)

`python -m os_optics_kit.numerical_jobs` runs Engine tasks and other numerical commands, measures their user and
system CPU time and applies one cumulative budget to all of them. Any client that can start a command can use it.
It decides no roles and edits no design. The host stays in charge of who may run what, and the delivery ledger stays
the record of a delivered set.

## Run one job

In a source checkout with the Engine installed, create a run with one minute of CPU time and two cores. Then run a
command after `--`. Its standard output is the result.

```sh
python -m os_optics_kit.numerical_jobs init run-cpu --run-id demo --budget-us 60000000 --cores 2
python -m os_optics_kit.numerical_jobs run run-cpu --job check --kind optics \
  --input cases/achromatic-imaging/project.json --cwd . -- \
  os-optics project paraxial cases/achromatic-imaging/project.json --components OBJ --wavelength-nm 587.56
python -m os_optics_kit.numerical_jobs status run-cpu
```

Every command prints one JSON document. `run` waits until the job is reconciled and exits with 0 for `succeeded`,
1 for `failed`, 2 for `transient`, 3 for `cancelled` and 4 for a refused request. A command starts in the job's own
empty directory. Give `--cwd` when it uses relative paths, as above. A command that writes a file puts it in
`$OS_OPTICS_JOB_DIR` and names it with `--result NAME`. `result` is the path of the published copy. A command that ends
with exit code 0 but leaves no result is `failed` with the reason `no_result`.

Many commands of the Engine and the Kit put their verdict on the design in the exit code: 0 passed, 1 missed a target,
2 undecided, 3 outside the model. The measurement is complete in all four cases, and 4 is a refusal. Name these codes with
`--result-exits`, or in Python with `result_exits=(1, 2, 3)`. The job is then `succeeded`, keeps its result and shows the
verdict as `exit_code`. Without it, every code but 0 makes the job `failed`:

```sh
python -m os_optics_kit.numerical_jobs run run-cpu --job nominal --kind optics --result-exits 1,2,3 \
  --input cases/achromatic-imaging/project.json --cwd . -- \
  os-optics project run cases/achromatic-imaging/project.json --out-dir run-nominal
```

Name only codes that your command uses for a finished result. A Python program that breaks off also ends with 1. If it
printed something before, that would be taken for the result, so let your own program write its result last, with
`--result NAME`.

The same runner in Python:

```python
import sys
from os_optics_kit import workflow_common as wc
from os_optics_kit.numerical_jobs import JobRequest, Limits, Runner

project = "cases/achromatic-imaging/project.json"
with Runner.create("run-cpu-python", "demo", Limits(budget_us=60_000_000, cores=2)) as runner:
    request = JobRequest(run_id="demo", job="check", kind="optics", input_sha256=wc.sha256_file(project),
                         argv=[sys.executable, "-c", "print(sum(range(10**6)))"])
    row = runner.run(request)
    print(row["status"], row["user_us"] + row["system_us"], runner.result(row["execution"]).read_text())
```

`submit` starts a job without waiting, `wait` returns its reconciled state and `cancel` ends it. Several runners and
command-line clients can use one run directory at the same time. They share its balance and its first stop. Keep the
directory on a local disk and outside the workspace of the team it measures.

`--input` hashes the files once more before the job is admitted, also after waiting for cores, and before the command is
released. Changed files are refused with `INPUT_CHANGED`, or end the job as `failed` with `input_changed` before the
command starts. Name regular files, not pipes. In Python, name them in `inputs`. With `--input-sha256` or `input_sha256` alone, nothing is compared.

## Limits

| Limit | Set by | When it is reached |
| --- | --- | --- |
| Cumulative CPU | `--budget-us` of the run | The run stops |
| Elapsed time | `--wall-limit-us` of the run | The run stops |
| CPU of one job | `--remaining-us` | That job is cancelled |
| End of one job | `--deadline-us`, relative to the start of the run | That job is cancelled |
| Cores in use together | `--cores` of the run and of each job | A new job is refused with `CAPACITY_BUSY`, or waits up to `--wait-s` |

`run` submits at once. While the cores are taken it submits again until `--wait-s` ends, and is then refused with
`CAPACITY_BUSY`. After that moment, or after Ctrl-C or SIGTERM, a waiting request starts nothing. The signal ends it with
`INTERRUPTED` and exit code 130.

CPU time is a sum over all executions, including failed, cancelled and retried ones. Two busy cores spend two seconds
of it per second. Elapsed time is reported separately and is never added to it. `--cores` is a rate. It reserves cores
and sets the thread variables of numerical libraries. The kernel enforces the rate only where the job's cgroup has a
CPU controller, and `quota` then reads `enforced`. A rate quota slows a job down. It does not limit what the job spends.

The first limit reached becomes `first_stop` and never changes. From then on nothing is admitted and no result is
published, including that of a job which ended by itself in the meantime. Running jobs are killed and reconciled.
Their late CPU time still counts: `spent_us` keeps the full amount and `overrun_us` the part above the budget. A job that
was cancelled or reached a limit while it was prepared never starts. `first_stop.spent_us` is what was measured by the
stop. When a job was still running at the elapsed limit or at a host decision, `first_stop.spend` reads `lower_bound`,
because the exact amount at that moment is not known. Counters
are read about 20 times a second, so expect an overrun of that order for each core in use. The client that started a job
reads its counters and applies the limits. While that client is suspended, for example with Ctrl-Z, its jobs continue
without them, and the overrun is recorded when it resumes.

## What the measurement proves

| `--boundary` | Measures | Proves |
| --- | --- | --- |
| `local` | The command and its descendants. On Linux this includes detached ones. A child whose parent discards its CPU time is not counted | Nothing about containment. The job has your rights and can ask another service to work for it |
| `cgroup` | Every process in the job's own cgroup-v2 leaf | The kernel counts and kills the leaf. A process with your rights could still move itself out |
| `strict` | The same leaf | The job also runs in a bubblewrap sandbox without cgroup access, host processes, network or service sockets, so it cannot leave the leaf |

`auto`, the default, uses `cgroup` when it is available and `local` otherwise. A named boundary is never downgraded. If
this process cannot prove it, the request ends with `BOUNDARY_UNAVAILABLE` and the missing parts. A repeated request does
not return an execution from a weaker boundary than the one it names. It is refused with `BOUNDARY_MISMATCH`. On Linux
every boundary needs process file descriptors and the list of child processes in `/proc`, to end detached work. A
container may block them. `probe` shows missing parts in advance and runs a short self-test:

```sh
python -m os_optics_kit.numerical_jobs probe
```

A leaf needs a cgroup that was delegated to this process or one you name with `--cgroup DIR`. On a systemd machine a
delegated scope provides it without any change to the system:

```sh
systemd-run --user --scope -p Delegate=yes python -m os_optics_kit.numerical_jobs probe
```

A strict job reads the file system and writes only its own directory. Point the caches of a tool there. `/tmp` and
`/run` are empty for it, so keep input files elsewhere. Of the run directory it sees its own folder and the published
results. A `--cwd` it could not see is refused with `STRICT_PATH`. A tool or licence server that needs the network
needs another boundary. Strict covers the processes of the job. It does not cover work a job requests through a socket
stored elsewhere in the file system.

A process that ignores `SIGCHLD` or sets `SA_NOCLDWAIT` makes the kernel discard the CPU time of its children. When
`local` sees this, it ends the job with `cpu_uncountable`, because no budget could hold. Processes that live only for a
few hundredths of a second can escape this check. Use `cgroup` or `strict` for such commands.

Under `local`, a host may put its own bubblewrap sandbox around a command. When such a job is killed, its processes end
first and the sandbox last, so that their CPU time still reaches the receipt.

| Platform | `local` | `cgroup` | `strict` |
| --- | --- | --- | --- |
| Linux with cgroup v2 | Detached descendants, live readings | Yes, where a cgroup is writable | Yes, with bubblewrap and user namespaces |
| macOS and other POSIX | Children that were waited for. CPU limits apply per process and at the end of the job | No | No |
| Windows | No | No | No |

macOS is covered by fixtures only and has not been run.

## Cancel, retry and restart

`cancel` asks the job to end with SIGTERM, kills what remains after `--grace-s` (2 s) and reconciles the spend. The job
is `cancelled` only then. The runner signals its own descendants and nothing else. A command that leaves processes
behind fails with `descendants_left`, because its result may be incomplete.

A command reports a temporary condition with exit code 75. Without any output it then becomes `transient`, and you may
submit the same request once more with `--attempt 2`. Nothing is retried automatically. Repeating a request returns the
first execution. A different request under the same job and attempt is refused.

If a client dies, its supervisor ends the job at once and writes the final CPU time. The next client reconciles it, or
use `recover`. The balance, the limits and the clock of the run continue. When a measurement is lost, for example
because the supervisor itself was killed, `spend` reads `lower_bound` and new jobs are refused with `SPEND_UNKNOWN`
until the host supplies the figures with `settle`. A job that ends meanwhile publishes nothing and becomes `transient`
with the reason `spend_unknown`. Its one retry is possible after `settle`. In `local`, first check that no process of that job is still running.
Only those seen in the last reading could be ended.

## Hand receipts to a host

`receipts` lists cumulative receipts in order. `args` has the fields the delivery ledger takes for a `receipt`:

```sh
python -m os_optics_kit.numerical_jobs receipts run-cpu --after 0 --actor host-1
```

Charge the increase between two receipts of one `execution`, once. A `running` receipt never carries a result. A final
one has `reconciled` true once its CPU time is complete. `verified` is true only for a boundary the host accepted when
it created the run: `strict` always, others with `init --accept`. The clients that run jobs cannot change this. Accept
`local` only for commands you trust. A finished job of another boundary stays unverified, and the ledger does not take
it, until the host attests its CPU time with `settle`. In Python, `ledger_receipts` refuses to pass over such a job and
names the ones to settle.

In a host session (`DSH_SESSION_ID`), `os-optics-kit jobs` is open to the designers of the delivery only, like the other
design commands. The host itself uses `python -m os_optics_kit.numerical_jobs` or the Python interface. These make no
delivery check, so the host has to keep them from its reviewers.

A result is accepted when the CPU time charged so far fits the budget. While the host can still correct an earlier part of
that time, the result is provisional, also that of a `strict` job. Its receipt has `verified` false, and
`evidence.awaiting` names the executions to settle first. `run` prints the same list as `awaiting`. `status` lists
everything the host can still correct under `unattested`, in the order it was charged, and a result waits for the first
`awaiting_count` of them. Do not build on a provisional result as a final one: it can still be withdrawn.

A correction counts in every result that was accepted after the corrected time was charged. The time of a job is charged
when the job ends, before its result is copied. When a correction puts a result outside the budget or the limit of its
job, the job becomes `cancelled` and the result is withdrawn. With the last awaited `settle`, each execution gets one
verified final receipt, `succeeded` with its result or `cancelled` without one. It never changes afterwards, and the order
in which the host settles the executions makes no difference. When every boundary is accepted and every measurement is
complete, nothing waits and the first final receipt is the verified one.

Give one adapter the task of submitting receipts, and keep the last `seq` as its cursor. With `--actor` each receipt is
an observation event. `--ndjson` prints one per line and nothing else.

Three situations the adapter has to expect from the delivery ledger:

- It crashed before it saved its cursor and submits a final receipt again. The ledger answers `ATTEMPT_INVALID` and
  charges nothing. Treat the receipt as delivered when the ledger already shows that job as ended.
- The ledger has the `job`, but the runner refused it, for example with `RUN_STOPPED`. Submit a verified `cancelled` receipt
  with zero CPU time and `reconciled` true. Otherwise the job stays pending and the delivery cannot be settled.
- The boundary is not accepted. The ledger then sees CPU time only after `settle`, and an edit made before that is
  recorded at the older spend, which decides its cut. Settle promptly, or accept the boundary when cuts matter.

A host can pass its own limits and requests as files. `init --manifest FILE` reads `run_id`, `budget_us`,
`wall_limit_us` and `physical_cores` from an `os-optics.run.v1` manifest. `run --request FILE` reads an
`os-optics.numerical-job.v1` request. The command itself always comes from the command line, never from the file:

```json
{"schema": "os-optics.numerical-job.v1", "run_id": "demo", "job": "focus-2", "attempt": 1, "kind": "optics",
 "input_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
 "remaining_us": 20000000, "deadline_us": 900000000}
```

`init --origin-ns` takes the host's `time.monotonic_ns()` at time zero, so receipts and other events share one clock.

## Use it from Codex, Claude Code or another agent

An agent application needs no change. Create the run yourself, then tell the agent to put the runner in front of its
numerical commands, for example in the instructions of the project:

```text
Run every optical or numerical command as
python -m os_optics_kit.numerical_jobs run /path/to/run --job NAME --kind optics --input FILE --cwd . -- COMMAND
The command has to print its result, or write FILE in $OS_OPTICS_JOB_DIR and add --result FILE.
Use a new NAME for each job. Exit code 3 or 4 with RUN_STOPPED means the budget is used up: stop and report.
```

This measures the commands the agent sends through the runner. It cannot see commands the agent runs directly, and an
agent with your rights can change the run directory. To enforce a budget, let the host start the numerical work itself
and use `strict`.
