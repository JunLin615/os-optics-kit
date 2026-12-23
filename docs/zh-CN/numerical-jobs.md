# 在统一的 CPU 预算下运行数值任务

[os-optics-kit](../../README.zh-CN.md) · [English](../en/numerical-jobs.md) · 简体中文

`python -m os_optics_kit.numerical_jobs` 运行引擎任务和其他数值命令，测量它们的用户态与内核态 CPU 时间，
并对全部任务使用同一份累计预算。凡是能启动命令的客户端都可以使用它。它不判断角色，也不修改设计。
谁可以运行什么仍由宿主决定，交付集合仍以交付账本为准。

## 运行一个任务

在已安装引擎的源码目录中，创建一次运行，给它一分钟 CPU 时间和两个核。然后在 `--` 之后写要执行的命令，
其标准输出就是结果。

```sh
python -m os_optics_kit.numerical_jobs init run-cpu --run-id demo --budget-us 60000000 --cores 2
python -m os_optics_kit.numerical_jobs run run-cpu --job check --kind optics \
  --input cases/achromatic-imaging/project.json --cwd . -- \
  os-optics project paraxial cases/achromatic-imaging/project.json --components OBJ --wavelength-nm 587.56
python -m os_optics_kit.numerical_jobs status run-cpu
```

每条命令输出一个 JSON 文档。`run` 等到任务对账完成才返回，退出码 0 表示 `succeeded`，1 表示 `failed`，
2 表示 `transient`，3 表示 `cancelled`，4 表示请求被拒绝。命令默认在任务自己的空目录中启动，使用相对路径时请像上例那样
给出 `--cwd`。需要写文件的命令把文件放在 `$OS_OPTICS_JOB_DIR` 中，并用 `--result NAME` 指明文件名。输出中的 `result`
是已发布副本的路径。退出码为 0 但没有留下结果的命令记为 `failed`，原因是 `no_result`。

引擎和 Kit 的许多命令用退出码表示对设计的判定：0 为通过，1 为未达到目标，2 为无法判定，3 为超出模型范围。这四种情况下测量
都已完成，4 则表示命令被拒绝。请用 `--result-exits` 列出这些退出码，在 Python 中用 `result_exits=(1, 2, 3)`。此时任务为
`succeeded`，结果得到保留，判定写在 `exit_code` 中。不列出时，除 0 以外的退出码都使任务变为 `failed`：

```sh
python -m os_optics_kit.numerical_jobs run run-cpu --job nominal --kind optics --result-exits 1,2,3 \
  --input cases/achromatic-imaging/project.json --cwd . -- \
  os-optics project run cases/achromatic-imaging/project.json --out-dir run-nominal
```

只列出您的命令在结果完成时使用的退出码。中途出错的 Python 程序也以 1 结束，如果它此前输出过内容，这些内容会被当作结果。因此请让
自己的程序在最后写出结果，并使用 `--result NAME`。

在 Python 中使用同一个运行器：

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

`submit` 启动任务后立即返回，`wait` 返回对账后的状态，`cancel` 结束任务。多个运行器和命令行客户端可以同时使用
同一个运行目录，它们共用余额和首次停止记录。请把该目录放在本地磁盘上，并放在被测团队的工作区之外。

`--input` 会在接受任务之前（包括等待空闲核之后）和放行命令之前再次计算文件的摘要。文件已改变时，请求以 `INPUT_CHANGED`
被拒绝，或在命令启动之前以 `failed` 结束，原因是 `input_changed`。请给出普通文件，不要使用管道。在 Python 中，用 `inputs` 列出这些文件。只给出
`--input-sha256` 或 `input_sha256` 时不做比较。

## 限额

| 限额 | 设置方式 | 达到时 |
| --- | --- | --- |
| 累计 CPU 时间 | 运行的 `--budget-us` | 整个运行停止 |
| 墙钟时间 | 运行的 `--wall-limit-us` | 整个运行停止 |
| 单个任务的 CPU 时间 | `--remaining-us` | 取消该任务 |
| 单个任务的截止时间 | `--deadline-us`，从运行开始算起 | 取消该任务 |
| 同时使用的核数 | 运行和各任务的 `--cores` | 新任务以 `CAPACITY_BUSY` 被拒绝，或最多等待 `--wait-s` |

`run` 会立即提交一次。核被占用时，它会反复提交，直到 `--wait-s` 用完，然后以 `CAPACITY_BUSY` 被拒绝。从那一刻起，或在收到
Ctrl-C 或 SIGTERM 之后，等待中的请求不会再启动任何命令。收到信号时以 `INTERRUPTED` 结束，退出码为 130。

CPU 时间是所有执行的总和，包括失败、取消和重试的执行。两个满载的核每秒消耗两秒 CPU 时间。墙钟时间单独报告，
从不计入 CPU 时间。`--cores` 限制的是速率：它预留核数，并设置数值库的线程数变量。只有任务的 cgroup 带有 CPU
控制器时，内核才会强制执行该速率，此时 `quota` 为 `enforced`。速率配额只会让任务变慢，不限制任务的总消耗。

最先达到的限额记为 `first_stop`，此后不再改变。从这时起不再接受任务，也不再发布结果，在此期间自行结束的任务
同样如此。正在运行的任务会被终止并对账。迟到的 CPU 时间仍然计入：`spent_us` 保留全部消耗，`overrun_us` 是超出
预算的部分。准备期间已被取消或已达到限额的任务不会启动。`first_stop.spent_us` 是停止时已测得的消耗。如果达到墙钟限额
或宿主决定停止时仍有任务在运行，`first_stop.spend` 显示 `lower_bound`，因为无法得知那一刻的准确数值。计数器每秒约读取 20 次，因此每个使用中的核会有相应量级的超支。启动任务的客户端负责读取计数器并执行限额。
该客户端被挂起时（例如按下 Ctrl-Z），任务会在没有限额的情况下继续运行，超支在客户端恢复后记录。

## 测量能证明什么

| `--boundary` | 测量范围 | 能证明什么 |
| --- | --- | --- |
| `local` | 命令及其后代进程。在 Linux 上包括已脱离的进程。父进程丢弃子进程的 CPU 时间时，这些子进程不计入 | 不证明隔离。任务拥有您的权限，可以请其他服务代为计算 |
| `cgroup` | 任务专用 cgroup v2 叶节点中的全部进程 | 由内核计数并终止叶节点中的进程。拥有您权限的进程仍可能把自己移出去 |
| `strict` | 同一叶节点 | 任务还在 bubblewrap 沙箱中运行，无法访问 cgroup、宿主进程、网络和服务套接字，因此不能离开叶节点 |

默认的 `auto` 在可用时使用 `cgroup`，否则使用 `local`。明确指定的边界不会降级。如果当前进程无法证明该边界，请求以
`BOUNDARY_UNAVAILABLE` 结束并列出缺少的条件。如果重复的请求指定了更强的边界，则不会返回较弱边界下的执行，而是以
`BOUNDARY_MISMATCH` 被拒绝。在 Linux 上，所有边界都需要进程文件描述符和 `/proc` 中的子进程列表，才能终止已脱离的进程。
容器可能会禁用它们。`probe` 可以提前显示缺少的条件，并运行一次简短的自检：

```sh
python -m os_optics_kit.numerical_jobs probe
```

叶节点需要一个已委派给当前进程的 cgroup，或用 `--cgroup DIR` 指定的 cgroup。在使用 systemd 的机器上，
委派的 scope 即可满足要求，不需要改动系统：

```sh
systemd-run --user --scope -p Delegate=yes python -m os_optics_kit.numerical_jobs probe
```

`strict` 任务可以读取文件系统，只能写自己的目录。请把工具的缓存指向该目录。任务看到的 `/tmp` 和 `/run` 是空目录，
因此输入文件要放在别处。在运行目录中，任务只能看到自己的目录和已发布的结果。任务看不到的 `--cwd` 以 `STRICT_PATH`
被拒绝。需要联网的工具或许可证服务器要使用其他边界。`strict` 覆盖任务自身的进程，不覆盖任务通过文件系统其他位置的
套接字请求的工作。

忽略 `SIGCHLD` 或设置 `SA_NOCLDWAIT` 的进程会使内核丢弃其子进程的 CPU 时间。`local` 发现这种情况时，以
`cpu_uncountable` 结束任务，因为任何预算都无法生效。只存在百分之几秒的进程可能逃过这项检查。这类命令请使用
`cgroup` 或 `strict`。

在 `local` 下，宿主可以在命令外再套一层自己的 bubblewrap 沙箱。强制终止这类任务时，先结束其中的进程，最后才结束沙箱，
使它们的 CPU 时间仍能计入收据。

| 平台 | `local` | `cgroup` | `strict` |
| --- | --- | --- | --- |
| 带 cgroup v2 的 Linux | 包括已脱离的后代，可实时读数 | 有可写的 cgroup 时可用 | 有 bubblewrap 和用户命名空间时可用 |
| macOS 和其他 POSIX 系统 | 只含已被等待回收的子进程。CPU 限额按进程生效，并在任务结束时检查 | 否 | 否 |
| Windows | 否 | 否 | 否 |

macOS 只用测试夹具覆盖，没有实际运行过。

## 取消、重试与重启

`cancel` 先用 SIGTERM 请任务结束，在 `--grace-s`（2 秒）之后终止剩余进程，再对账其消耗。此后任务才变为
`cancelled`。运行器只向自己的后代进程发送信号。留下后台进程的命令以 `descendants_left` 失败，因为它的结果可能不完整。

命令用退出码 75 报告临时故障。若没有任何输出，任务变为 `transient`，此时可以用 `--attempt 2` 把同一请求再提交
一次。运行器从不自动重试。重复提交同一请求会返回第一次的执行。任务名和尝试次数相同但内容不同的请求会被拒绝。

客户端意外退出时，监管进程立即结束任务并写下最终 CPU 时间。下一个客户端会完成对账，也可以使用 `recover`。
运行的余额、限额和时钟保持连续。如果测量丢失，例如监管进程本身被终止，`spend` 显示 `lower_bound`，新任务以
`SPEND_UNKNOWN` 被拒绝，直到宿主用 `settle` 提供数值。在此期间结束的任务不发布结果，状态为 `transient`，原因是
`spend_unknown`。在 `settle` 之后可以使用它唯一的一次重试。使用 `local` 时，请先确认该任务没有仍在运行的进程，
因为只有最后一次读数中出现过的进程才能被终止。

## 把收据交给宿主

`receipts` 按顺序列出累计收据。`args` 包含交付账本的 `receipt` 操作所需的字段：

```sh
python -m os_optics_kit.numerical_jobs receipts run-cpu --after 0 --actor host-1
```

对同一 `execution`，只把相邻两张收据之间的增量计入一次。`running` 收据从不带结果。最终收据在 CPU 时间完整时
`reconciled` 为 true。只有宿主创建运行时接受的边界才会使 `verified` 为 true：`strict` 始终被接受，其他边界用
`init --accept` 指定。运行任务的客户端不能更改这一选择。只对您信任的命令接受 `local`。其他边界下完成的任务保持未验证，
账本不会接收，直到宿主用 `settle` 确认其 CPU 时间。在 Python 中，`ledger_receipts` 遇到这样的任务会拒绝继续，
并列出需要确认的执行。

在宿主会话（`DSH_SESSION_ID`）中，`os-optics-kit jobs` 与其他设计命令一样，只对该交付的设计者开放。宿主自身使用
`python -m os_optics_kit.numerical_jobs` 或 Python 接口。这两种方式不做交付检查，因此宿主须自行阻止审阅者使用它们。

当已计入的 CPU 时间符合预算时，结果被接受。只要宿主还可能更正其中较早的部分，这个结果就是暂定的，`strict` 任务的结果也
一样。它的收据中 `verified` 为 false，`evidence.awaiting` 列出需要先确认的执行。`run` 以 `awaiting` 输出同一列表。
`status` 在 `unattested` 中按计入顺序列出宿主仍可更正的全部执行，一个结果等待其中的前 `awaiting_count` 个。请不要把暂定结果
当作最终结果使用，它仍可能被撤回。

更正会计入在该时间计入余额之后被接受的每一个结果。任务的时间在任务结束时计入，早于结果的复制。如果更正使某个结果超出预算
或该任务的限额，任务变为 `cancelled`，结果被撤回。最后一个被等待的执行经 `settle` 确认后，每个执行得到一张经过验证的最终收据：
带结果的 `succeeded`，或不带结果的 `cancelled`。此后它不再改变，宿主确认各个执行的先后顺序也不影响结果。如果所有边界都被接受
且所有测量都完整，就没有任何等待，第一张最终收据即为已验证的收据。

请只让一个适配器提交收据，并把最后一个 `seq` 作为游标保存。使用 `--actor` 时，每张收据是一个观测事件。
`--ndjson` 每行只输出一条，不输出其他内容。

适配器须预料到交付账本的三种情况：

- 适配器在保存游标之前崩溃，之后再次提交同一张最终收据。账本返回 `ATTEMPT_INVALID`，不计入任何时间。如果账本已显示该任务
  结束，请把这张收据视为已送达。
- 账本已有该 `job`，但运行器拒绝了它，例如返回 `RUN_STOPPED`。请提交一张已验证的 `cancelled` 收据，CPU 时间为零，`reconciled` 为
  true。否则该任务一直处于等待状态，交付无法结算。
- 边界未被接受。此时账本只有在 `settle` 之后才能看到 CPU 时间，在此之前的编辑按较早的用量记录，并据此确定所属的截点。请及时
  确认；如果截点很重要，请接受该边界。

宿主可以用文件传入限额和请求。`init --manifest FILE` 从 `os-optics.run.v1` 清单读取 `run_id`、`budget_us`、
`wall_limit_us` 和 `physical_cores`。`run --request FILE` 读取 `os-optics.numerical-job.v1` 请求。
要执行的命令始终来自命令行，从不来自该文件：

```json
{"schema": "os-optics.numerical-job.v1", "run_id": "demo", "job": "focus-2", "attempt": 1, "kind": "optics",
 "input_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
 "remaining_us": 20000000, "deadline_us": 900000000}
```

`init --origin-ns` 接受宿主在运行零点读到的 `time.monotonic_ns()`，使收据与其他事件使用同一时钟。

## 在 Codex、Claude Code 或其他智能体中使用

智能体应用不需要任何修改。先自行创建运行，再告诉智能体在数值命令前加上运行器，例如写入项目说明：

```text
Run every optical or numerical command as
python -m os_optics_kit.numerical_jobs run /path/to/run --job NAME --kind optics --input FILE --cwd . -- COMMAND
The command has to print its result, or write FILE in $OS_OPTICS_JOB_DIR and add --result FILE.
Use a new NAME for each job. Exit code 3 or 4 with RUN_STOPPED means the budget is used up: stop and report.
```

这样测量的是智能体通过运行器发出的命令。运行器看不到智能体直接执行的命令，而拥有您权限的智能体也能修改运行目录。
若要强制执行预算，请由宿主自己启动数值任务，并使用 `strict`。
