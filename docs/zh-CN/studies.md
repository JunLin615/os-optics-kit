# 研究：规划、执行、汇总、展示

[os-optics-kit](../../README.zh-CN.md) · [English](../en/studies.md) · 简体中文

参数扫描、灵敏度或公差研究以及一组候选设计，都由许多相互独立的引擎评估组成。套件把它们分成四步，
每一步都读写同一个研究目录：

| 步骤 | 写出 | 命令 |
| --- | --- | --- |
| 规划 | `study.json`、`plan.jsonl`、`requests/<id>.json`（运行前写好每个样本的 Project）、`patterns/`（这些 Project 绑定的[图案文件](modulator.md)） | `sweep` / `sensitivity` / `tolerance` 加 `--plan-only`，`study candidates ... --plan-only` |
| 执行 | `samples/<id>/{project.json, run/, sample.json}`、`journal.jsonl`（`--evaluator session` 时没有 `run/`，见下文） | `study run STUDY [--workers N]` |
| 汇总 | `table.csv`、`summary.json`（以及工具自己的分析、图和报告） | `study aggregate STUDY` |
| 展示 | 结果图、报告、比较和演示材料 | `plot`、`report`、`compare`、`present` |

不加 `--plan-only` 时，工具通过同样的函数一次完成全部步骤。任何一步都可以从上一步的文件开始：执行先前
写好的规划、汇总已保存的样本、展示已保存的研究。执行之后的步骤都不运行引擎。
`os-optics-kit zoom SPEC.json --out DIR --study` 把[变焦研究](zoom.md)求得的配置写成 `DIR/study` 中的扫描研究
（参数 `efl_mm`）并执行它，因此下文的命令同样适用于它。

属于某个需求的 Project 完成一项研究后，在设计树中记为一个节点，而不是每个样本一个节点：命令的输出在 `node` 下
给出它（[完成的运行自动成为节点](design-tree.md#完成的运行自动成为节点)）。

### 选择研究方法

- 规划[分组物理偏差](physical-tolerances.md)，按实物编号[锁定每个工况的调焦量](locked-focus.md)，再做[配对与独立留出复验](paired-tolerance.md)。
- 用[分组干预](sensitivity-interventions.md)追查哪些偏差造成失效。用[温度研究](thermal-study.md)检查材料适用范围、结构变化和焦点漂移。
- [约束策略](constraint-policy.md)指定哪些工艺检查只供诊断，哪些要进入搜索或逐件验收。

### 研究带配置的 Project

一次扫描、灵敏度或公差研究只评估一个配置。在规格中用 `"configuration": "wide"` 指定它；每个样本都是该配置下的
Project 加上该样本的改动。不指定时，规格在任何运行之前就被拒绝（`CONFIGURATION_REQUIRED`；Project 未声明的 id 为
`CONFIGURATION_UNKNOWN`；两者都列出可用的 id）。要比较各配置，用同一规格对每个配置各运行一次。
`os-optics project run` 得到的两个配置的运行可以直接比较：

```bash
os-optics-kit compare run/configurations/wide run/configurations/tele --project zoom.json --out cmp
```

## 用多个工作进程运行研究

```bash
os-optics project example --kind focus > project.json
os-optics-kit sweep sweep.json --base project.json --out study --workers 4
```

`sweep.json` 是针对该 Project 的扫描规格：`os-optics-kit skills show sweep` 给出一个示例，
[扫描透镜间距](workflows.md#2-扫描透镜间距)说明其中的键。

`--workers 4` 一次启动四个工作进程，每个进程只导入一次引擎，随后持续评估样本直到研究完成。结果与串行
运行相同：`table.csv` 和 `summary.json` 按规划顺序列出样本，数值和结果哈希一致；只有 `seconds`、每条
记录的 `timing`、运行它的工作进程以及 `study.json` 中的执行信息不同。`--workers auto` 根据待运行的样本数
及其运行时间估算总耗时。加 `--resume` 时取本研究已完成样本 `timing.run_s` 的中位数。新研究先逐个运行最初的
样本并计时，通常为两个：其中最长的一个包含一次性的启动时间，因此不计入。一旦工作进程（每个启动约 4 s）能为
其余样本至少节省 10 % 的时间，就由最多 4 个工作进程接手；否则继续串行，`auto` 在每个样本之后重新判断。
`study.json` 的 `execution.workers_choice` 记录所依据的数值（`seconds_per_sample`、
`seconds_per_sample_source`、`measured_samples`，以及选择时剩余的 `samples`）。该估算按串行的单样本速度计算
每个工作进程，每个工作进程的启动时间（4 s）是固定估计值。每个工作进程的内存按已测样本的峰值计算（至少 150 MiB），
合计不超过可用内存的 80 %。下文的实测显示工作进程更慢，
因此 `auto` 可能高估较多工作进程的收益。指定 `--scheduler serial` 时，`--workers auto` 串行运行。

每个工作进程只使用一个数值库线程（`OPENBLAS_NUM_THREADS`、`OMP_NUM_THREADS`、`MKL_NUM_THREADS`），使
工作进程数 x 线程数不超过逻辑 CPU 数；超过时请求被拒绝。工作进程启动之前，命令先取得每个 Project 指定的
目录版本，因此能串行运行的研究也能用工作进程运行。`--time-limit-s` 和 `--max-memory-mib` 限制每次评估：
引擎的运行监视器在检查点（每次阶段切换以及长阶段内部）读取它们并在该处停止运行；超过时间限制五秒仍未返回
的工作进程会被终止（带补偿的公差样本最多进行 `compensation.max_evaluations + 2` 次引擎运行，按相应倍数的
时间限制计算）。两种情况下样本都记为 `CANCELLED`，错误代码为 `RUN_STOPPED`，原因（`TIME_LIMIT`、
`MEMORY_LIMIT`）作为问题代码。串行调度器没有其他抢占方式。

## 读取命令和样本结果

先用 `os-optics-kit study status study` 检查已有研究。对保留了运行目录的样本，可以继续用
`os-optics-kit summary RUN` 和 `os-optics-kit view RUN --once` 检查。每条命令的 `exit_code`
只表示本次进程的退出码。仅凭运行目录无法确定当初写出它的进程如何退出。

- **研究。** `progress` 和 `execution.state` 描述整个批次。`states` 统计任务状态，`by_execution`
  统计有记录的引擎执行情况，`outcomes` 统计样本的目标判定结果。任务可以是 `COMPLETED`，同时引擎拒算
  （`RUN_REFUSED`），样本结果为 `ERROR` 且没有运行目录。请查看 `refusals.shown` 和
  `samples/<sample_id>/sample.json` 中完整的 `error.problems`。简表中的 `execution.refused` 只计本次执行时规划器拒绝的样本。
  `refusals.total` 统计当前所有样本记录中的规划器拒绝和引擎拒算，也包含复用的记录。
  仅凭 `run_dir` 为空无法判定拒算，session 评估器可以算完但不保存运行目录。
  扫描或候选研究的样本若全部为 `ERROR`，就没有算出任何结果：状态为 `NO_RESULT`（退出码 4），`no_result` 按错误代码计数，
  并给出第一个样本的错误。
- **样本。** 候选研究输出统计所有拒算样本，包含前十行以外的样本。`table.csv` 和 `summary.json`
  的每一行都保留 `state`、`refused`、`execution_outcome`、逐项目标状态和判定，以及按观测面 ID
  记录的功率状态 `observation_power_states`。命令输出中的 `observations_by_power_state` 按所有样本
  中的观测面计数。旧档案只能从保存了功率状态的目标行还原对应观测面，缺少记录的观测面不计数。
- **单次运行。** `summary` 根据声明的目标和执行情况返回退出码。例如，三个几何目标都达成时，
  `requirement_outcome` 可为 `PASS`，退出码为 0，同时 `status` 和观测面的 `quantity_state`
  都为 `OUT_OF_MODEL_SCOPE`。请根据 `notices` 中列出的目标或观测面查看说明和问题代码。
  如果旧运行缺少执行记录，`summary` 会提示 `EXECUTION_NOT_RECORDED` 并返回退出码 3。
  各项目标判定原样保留。即使目标全部达成或未声明目标，`requirement_outcome` 也会标为 `UNKNOWN`。
  使用以 W 为单位的功率时，核对 `power_complete` 和引擎给出的边界。上界缺失或为 null 时不可估算透过率。
  `untraced_power_W` 和可选的 `untraced_power_parts` 仅供诊断。各项贡献可能重叠，合计可能超过输入功率。
  不可将其与已追迹功率相加或视为损耗。系统账本守恒也不能证明观测面功率已知。
- **查看器。** 即使只有未计算的预览或部分完成的运行，`view --once` 也可返回退出码 0 和
  `scene_available: true`。使用数值前查看快照中的 `result_mode`、`execution`、`target_summary`、
  `quantities` 和 `notices`。

## 中断、查看与续跑

```bash
os-optics-kit sweep sweep.json --base project.json --out study --plan-only
os-optics-kit study run study --workers 2      # 中途 Ctrl-C：退出码 130，正在运行的样本记为 CANCELLED，其余为 NOT_RUN
os-optics-kit study status study               # 状态、执行信息、最近的日志事件
os-optics-kit study run study --resume         # 只运行没有完成记录的样本
```

无论有几个工作进程，Ctrl-C 都会停止整个研究：正在运行的样本被取消，不再启动其他样本，`study.json` 的
`execution.state` 变为 `CANCELLED`，命令以退出码 130 结束，并给出可续跑的 `next` 命令。同一时间只有一次
执行占用一个研究目录（`owner.json`，执行结束时删除；`owner.lock` 一直保留，确保同一时刻只有一个进程
能取得占用权）：只要前一次执行的进程仍在运行，对该目录再执行 `study run`、规划命令或 `study aggregate` 都会以
`STUDY_RUNNING` 被拒绝；`study status` 也只在该进程运行期间报告 `RUNNING`（进程未完成就结束时报告
`INTERRUPTED`；续跑会接管该研究）。研究目录所在的文件系统不支持文件锁时，命令以 `STUDY_LOCK_UNAVAILABLE`
被拒绝：请改用本地磁盘上的目录。

每条样本记录在结果类别（`outcome`）之外还有一个作业状态 `state`：`COMPLETED`（引擎给出结果或拒绝了该
设计）、`REFUSED`（规划时无法构建该样本）、`FAILED`、`CANCELLED`（被限制或取消停止）或 `NOT_RUN`，并记录
产生它的评估器 `evaluator`。续跑时保留请求未变、已完成且由同一评估器产生的记录，读回已完成但缺少记录的
运行目录（仅限默认评估器：其他评估器的记录包含的不止该次运行，这样的样本会重新运行），并运行其余样本；`journal.jsonl` 记录哪些样本被复用、哪些实际运行。评估器以其 `module:function`
名称标识；从 Python 传入、没有这种名称的函数（lambda、嵌套函数）没有标识，续跑会重新运行它产生的样本，
`study status` 会在 `resume_note` 中说明这一点。请求由其 Project、所选目标、
请求的输出和种子（带补偿的公差样本还包括其补偿的目标函数、补偿器和求解设置）的 SHA-256 标识：用 `--resume` 和修改后的规格重新运行工具时，只运行请求发生变化的样本
（保留的记录采用新规划的标签）；公差研究在种子不变时增大 `--samples`，已运行的样本保留。随附的工具在规划
时抽取所有随机值（公差研究：由规格中的 `seed` 抽取，写入每个样本的 Project），因此其请求的 `seed` 为 null；
自行抽取随机数的评估器可用 `sample_seed(study_seed, sample_id)` 得到请求种子，它与执行顺序无关。用其他引擎构建
或目录版本规划的研究，`study run` 无论是否加 `--resume` 都会拒绝（`STUDY_IDENTITY_CHANGED` 指出变化的
字段）：用其规划命令加 `--overwrite` 重新规划。

规划时，工具把 Project 绑定的调制器图案文件从 Project 所在文件夹复制到 `patterns/`；每次评估再把它们放在样本的
`project.json` 旁边，因此每个样本都可以就地检查和运行。图案文件缺失，或其 SHA-256 与 Project 所写不符时，该样本记为
`REFUSED`，代码为 `MODULATOR_PATTERN_MISSING` 或 `MODULATOR_PATTERN_HASH_MISMATCH`，并写明文件名和查找的文件夹。
恢复文件后，用 `--resume` 重新执行规划命令即可。

续跑时，即使已有结果，工具也会核对磁盘请求与规划。内置评估器还会核对样本的 `project.json` 与请求内容，
并在样本记录仍存在时比较文件摘要。对已保存的 `run_project` 结果，工具还会验证引擎文件清单，
核对 Project 和引擎构建，并比较样本记录中的结果标识、结果类别和目标。补偿求解成功的样本还会核验补偿后的运行。
缺少证据或文件损坏时，只重跑受影响的样本。会话记录、明确指定 `run_directory: false` 的请求、拒绝记录及自定义
评估器仍按各自规则复用。会话附带的完整运行由 `--keep-runs` 单独核验。

## 核算研究和外部作业成本

```bash
os-optics-kit study budget study --quota-core-min 30 --reserve-core-min 4
os-optics-kit study budget --receipt serial.csv --quota-exclusive-min 10
```

第一条命令读取当前没有执行任务的研究目录。每次尝试按工作进程实际占用的评估秒数除以 60 折算核分钟。
补偿求解中的试算只计一次，排队和启动进程的时间不计。多线程评估的进程占用时间与 CPU 时间可能有差别。
日志保留失败、重试及 `--keep-runs` 额外完整运行的成本，复用结果不再计费。旧日志缺少计时时，工具从仍保存的
样本及其最近一次附加完整运行中读取耗时，`worker.legacy_run_times` 给出采用该方式的次数。缺失的尝试编号
计入 `worker.unmetered`。例如，只保留第 3 次尝试的计时时，仅计入本次耗时，前两次列为未计量。

第二条命令读取串行作业 CSV。可将以下内容保存为 `serial.csv`。

```csv
code,category,start,end,exit,wall_s,cpu_s
batch,wrapper,2025-01-01T10:00:00Z,2025-01-01T10:02:00Z,1,120,
check,native,2025-01-01T10:00:30Z,2025-01-01T10:01:30Z,1,60,
report,workflow,2025-01-01T10:02:00Z,2025-01-01T10:02:10Z,0,10,6
```

例中的检查失败，独占资源 1 分钟。包装进程不追加费用，报告用了 0.1 核分钟。`workflow` 只填独立流程的 CPU 秒数。
`preparation` 仅按记录的 `cpu_s` 计费。`native`（也支持 `ZOS`）采用 `wall_s`。时间戳需含 UTC 偏移。
同一份账单按一项独占资源核对时间重叠。若某项独占作业尚在运行，后续作业已开始，工具会拒绝该账单。

可以同时提供研究目录和多个 `--receipt FILE`。单份 JSON 作业回执沿用相同字段，类别默认为 `native`。
`attempt` 为正整数，默认 1。重试时保持 `code` 与 `request_hash` 不变，增加尝试编号。输入哈希应由作业执行方
对输入和工况计算 SHA-256。同次尝试的重复快照只计一次。重试回执包含 `previous_record_sha256` 时，一并提供
上次的 JSON 回执，工具会核对原文件字节。只提供 CSV 中的摘要无法完成核验。从 1 起缺失的尝试编号以及未能
核验的前次回执列入 `unchecked_predecessors`。
`--check-resume CODE SHA256` 在输入哈希缺失或不同时拒绝续接。
回执文件本身的哈希不足以核对输入。检查结果为 `WAIT`、`RETRY` 或 `CHECK_OUTPUTS`。复用前还须通过原工具核验
保存的输出。核算不会执行回执中的命令。

`core` 合计工作进程等效核分钟和工作流 CPU 核分钟。`exclusive` 单列独占分钟。两个账户都区分已记账的
`booked_min` 和预留的 `reserved_min`，以两者之和 `accounted_min` 抵扣调用方指定的可选配额。
独占预留可用 `--reserve-exclusive-min` 指定。该命令只读核算。生成报告时退出码为 0，超额为 1，作业未结、
缺少前次回执或工作进程缺少计时为 2，输入被拒绝为 4。Python 入口为 `os_optics_kit.study.study_budget`。

## 读取进度和结果

`study status` 报告 `progress`（`NOT_RUN`：没有样本有结果；`PARTIAL`；`EXECUTED`）和 `next` 命令。读取已保存
研究的命令（`study aggregate`、`plot sweep`、`report`、`compare`、`present`）遇到没有可读结果的研究时以退出码 4
拒绝，并把该命令作为 `next` 给出：

| 错误 | 研究的情况 | `next` |
| --- | --- | --- |
| `STUDY_NOT_RUN` | 已规划（`--plan-only`）但从未执行，或在第一个样本之前被取消 | `study run DIR`（已有样本记录时加 `--resume`） |
| `STUDY_INCOMPLETE` | 只执行了一部分（被中断、取消，或之后重新规划过），且此后未汇总 | `study run DIR --resume`；或用 `study aggregate DIR` 汇总已运行的部分 |
| `STUDY_NOT_AGGREGATED` | 每个样本都有结果，但没有 `summary.json` | `study aggregate DIR` |
| `STUDY_RUNNING` | 正在执行 | 等待其结束，或停止它 |

对只执行了一部分的研究，`study aggregate` 写出的表格中其余样本为 `NOT_RUN` 行，并以退出码 2 结束：状态为
`INCOMPLETE`，规划工具自身的状态记为 `analysis_status`，并给出没有结果的样本 `without_result` 和 `--resume`
命令；在规划改变或新的执行开始之前，其他读取命令接受这份表格。`present build` 在使用该研究的素材上报告这些
代码。失败、被拒绝、受时间或内存限制停止以及被 `stop_on` 停止的样本都算作有结果。

## 物理误差分组

同批材料、径向偏心限值或同一面的合成 PV 预算可用[物理分组](physical-tolerances.md)描述。
`tolerance SPEC --replay-samples SOURCE --out NEW` 读取已存偏差并施加到兼容的设计，无需重新抽样。
默认的独立抽样方式保留原有序列和文件格式。

## 带补偿的公差研究

公差规格可以声明 `compensation`：若干补偿器（每个是一组带 `"$value"` 的编辑操作，以及单位、标称值和边界）和一个
基于研究目标的目标函数。对每个样本，工具先运行装配后（as-built）的 Project，再在边界内求解使目标函数最小的补偿器
偏移量，并运行补偿后的 Project。案例 [expansion-focus](../../cases/expansion-focus) 对其聚焦平面重新调焦：

```bash
os-optics-kit cases copy expansion-focus --dest .
cd expansion-focus
os-optics-kit tolerance studies/tolerance_expander_refocus.json --out refocus
os-optics-kit tolerance studies/tolerance_expander_refocus.json --out refocus-plan --plan-only
os-optics-kit study run refocus-plan --evaluator os_optics_kit.study.compensation:run_compensated
```

每个样本保留其装配后的记录，`table.csv` 另外列出补偿后的结果（`compensated:*` 列）和求解情况（`compensation:*`、
`compensator:*`）。`counts`、目标分布和退出码都是装配后的结果；标准输出和 `summary.json` 中的 `compensation` 块
给出装配后与补偿后的计数以及各次求解的状态 `states`：`SOLVED`；`FAILED` 并附原因（`NOT_CONVERGED`、`BOUNDS_HIT`、
`WORSE_THAN_AS_BUILT` 等），该样本保留装配后的结果；或 `NOT_EVALUATED`。任何运行之前，补偿器的编辑操作先在偏移量
0 和两个边界处应用一次；未通过的规格被拒绝（`SPEC_INVALID`、`NOMINAL_MISMATCH`、`COMPENSATOR_OVERLAP`），不写出
研究。`--no-compensation` 只按装配后的状态运行同样的样本。

每次一维搜索在区间内取抛物线步，抛物线步无效时改取黄金分割步。研究会记录所用方法；在 `compensation` 中写
`"line_search": "golden"` 则使用早期版本的黄金分割搜索，运行次数约为三倍。`--resume` 沿用研究所记录的方法。

求解在评估器 `os_optics_kit.study.compensation:run_compensated` 中进行，`study.json` 记录了它。
`study run` 和 `tolerance SPEC --resume` 都使用所记录的评估器，`--plan-only` 给出的 `next` 命令包含它；指定其他评估器会在
写入任何内容之前被拒绝（`EVALUATOR_MISMATCH`）。使用 `--evaluator session` 时，求解在 `os_optics_kit.study.compensation:run_compensated_session` 中进行，它用[会话评估器](#会话评估器与保留的运行)评估每个装配后、求解过程中和补偿后的 Project。由其他评估器写出的样本记录
（例如研究尚未记录评估器时留下的记录）报告为 `NOT_EVALUATED`（`COMPENSATION_NOT_RUN`）。规格的键、求解器、检查和运行次数见
`os-optics-kit skills show tolerance compensation.md`。

规格可以写明自己的目标 `"yield_goal": {"pass_fraction": 0.9, "stage": "as_built"}`（`stage` 为 `as_built`（默认）或
`compensated`，后者需要补偿）。它在任何运行之前检查（`SPEC_INVALID`），并作为 `yield_goal` 记录在 `summary.json` 和标准输出中；
研究不以它评判任何东西，计数和退出码都不变。把设计标记为交付时，会将它与该需求第一个公差研究的目标比较
（[验收标准改了什么](design-tree.md#验收标准改了什么)）。

工具不读取的顶层规格键（例如拼错的 `"yield_target"`，或其他工具的键）不起任何作用。它不会被拒绝，因此带有自己注释的规格仍能运行，
但 `os-optics-kit tolerance` 会在标准错误输出的一行 `{"warning": {"code": "SPEC_UNKNOWN_KEYS", "unknown": [...], "known": [...]}}`
和标准输出的 `spec_warnings` 中列出它。`os-optics-kit sweep` 和 `os-optics-kit sensitivity` 对各自的键也这样处理（`sensitivity`
的 `--intervene` 规格则拒绝未知键）。读取研究结果之前请先检查这一警告。

若要为每件产品在各物距上分别锁焦，见[分工况锁焦与逐件验收](locked-focus.md)。
可选的 `conditions` 模式将光学与装配结论分列，并按工况分别计算运行预算。

## 公差报告

`os-optics-kit export tolerance-report` 读取一个已完成的公差研究，并可选地读取同一基准 Project 的灵敏度研究。它据此
写出公差预算、蒙特卡洛良率和补偿器。它只读取研究文件，不需要引擎。接着上面的例子：

```bash
os-optics-kit sensitivity studies/sensitivity_expander.json --out sens
os-optics-kit export tolerance-report --tolerance refocus --sensitivity sens --out refocus-report
```

`refocus-report/` 中有 `tolerance-report.json`、`tolerance-report.md` 和 `loss-log.json`。损失日志的格式与
`export zmx` 相同。对公差研究的每个目标，报告给出：

- **公差** `T`：参数分布允许的最大偏移量，即其边界的 max(|low|, |high|)。uniform(-a, a) 为 `a`，截断于 ±k sigma 的
  正态分布为 `k` sigma。
- **灵敏度** `S`：灵敏度研究在标称值处给出的目标导数，按参数名匹配。报告从不估算导数：灵敏度研究中没有的参数，其贡献为
  null 并附原因。
- **贡献** `|S × T|`，公差先换算为灵敏度参数的单位。共轴透镜的偏心或倾斜一阶导数接近零，灵敏度研究以
  `NEAR_EXTREMUM` 标出；此时贡献为 `|S × T| + |C| T² / 2`，`C` 是该研究的二阶差分，写在该行的备注中。
- **RSS 总量** `sqrt(Σ 贡献²)`，以及每个参数的 **RSS 占比** `贡献² / Σ 贡献²`。
- **余量** `B`：目标标称值到最近边界的距离。只有精确的标称值才给出余量，判定规则是 kit 的精确值规则，作用于标称样本
  记录。`BOUNDED`、`QUANTITY_UNKNOWN`、`OUTSIDE_MODEL`、`UNDECIDED` 或 `NO_VALUE` 的值不给出余量、RSS / 余量和反向
  公差；`nominal_value_kind` 给出值的类别，`NOMINAL_NOT_EXACT` 记入损失日志。缺少该记录时，类别取自 `summary.json`
  中的副本，它无法证明值是精确的：类别为 `UNVERIFIED`，不给出余量。
- **反向公差** `sqrt(share) × B / |S|`：该参数单独占用 `B²` 的这一份额时的公差。有二阶差分时，它是贡献等于
  `sqrt(share) × B` 的 `T`。份额默认为 1/N（N 为有贡献的参数
  个数），可用 `--share` 指定。

以 `"value_use": "reported"` 运行的灵敏度研究可能对非精确值做差分。这样的导数不给出贡献（`SENSITIVITY_NOT_EXACT`）。

良率为 PASS 样本数 / 样本数，给出装配后的良率，带补偿时还给出补偿后的良率。每个良率附 Wilson 95 % 得分区间
`(p + z²/2n ± z sqrt(p(1 − p)/n + z²/4n²)) / (1 + z²/n)`，z = 1.959963984540054。预算不计入
补偿器，报告在数值旁注明这一点：应与装配后的良率比较。

每个参数要么绑定到一个元件、一个面和一个制造字段，要么列为 `PARAM_UNBOUND`。规格可以为参数或补偿器声明
`"binds": {"element": "L2", "surface": null, "field": "axial"}`。否则从无歧义的编辑操作推断绑定：
`set_optical_model_value` 的路径（例如 `/surfaces/1/radius_mm`）给出第二个面的字段 `R`；对单个元件沿或绕其自身
某一轴的 `transform` 给出 `axial`、`decentre_x`、`decentre_y`、`tilt_x`、`tilt_y` 或 `roll`。镜头记录中的面绑定到
包含该面的成员，例如元件 `OBJ/L1`；倾斜或移动该成员的 `transform_member` 同样绑定到它。
`TOLERANCE_NOT_SIMULATED` 列出两类效应：

- 引擎无法模拟的效应：面形误差和玻璃均匀性；
- Project 元件中没有任何参数扰动的字段：半径、顶点位置、偏心、倾斜、轴向位置，以及折射率和阿贝数等级。

灵敏度研究属于另一个基准 Project、同名参数扰动的是别的量、单位不兼容，或研究以 `--zero-tolerance` 运行，都会产生
`REFUSED` 条目并以 1 退出。三个文件仍会写出，被拒绝的量为 null。无效输入以 4 退出，不写任何文件；良率计数不是满足
0 ≤ 分子 ≤ 分母的整数也属于无效输入（`STUDY_INVALID`）。详见
`os-optics-kit skills show export tolerance-report.md`。

## 候选设计与外部搜索代码

```bash
os-optics-kit study candidates a.json b.json c.json --out cand --targets spot_radius --workers 2
os-optics-kit compare cand
```

每个 Project 文件是一个样本（`param:candidate` 为其序号，标签 `candidate` 为不含 `.json` 的文件名）。
优化器保留自己的顺序步骤，把每一批相互独立的评估交给执行器。下面的脚本用两个工作进程评估 Project
`a.json` 和 `b.json`，并打印每个样本的结果类别和目标值：

```python
import json
from pathlib import Path

from os_optics_kit.study import collect_records, execute_study, make_request, plan_study, study_header


def evaluate(documents, study_dir, workers=2):
    requests = [make_request(f"s{i:04d}", document, selected_targets=["spot_radius"])
                for i, document in enumerate(documents, start=1)]
    plan_study(study_dir, study_header("my-search.batch"), requests)
    execute_study(study_dir, workers=workers)
    return collect_records(study_dir)  # [(plan entry, record)] in plan order


if __name__ == "__main__":
    batch = [json.loads(Path(name).read_text(encoding="utf-8")) for name in ("a.json", "b.json")]
    for entry, record in evaluate(batch, "batch-01"):
        print(entry["sample_id"], record["outcome"], {t["id"]: t["value"] for t in record["targets"]})
```

使用多个工作进程时，执行器启动的工作进程会导入调用它的脚本：请把调用放在 `if __name__ == "__main__":`
之下。否则工作进程无法启动：指定数量时每个样本都记为失败，`workers="auto"` 则在调用进程内运行新研究。
每一批使用新的研究目录：对样本已经运行过的目录，`execute_study` 除非以 `resume=True` 调用，否则会
拒绝（`STUDY_STARTED`）。评估器（每个请求一次引擎运行）和调度器都是 `execute_study` 的参数；调用方可以
传入自己的函数 `f(request, sample_dir, limits) -> record`。调度器对象一旦被取消（调用 `cancel()`，或在它
运行期间按 Ctrl-C），在调用其 `reset()` 之前不再运行任何作业：续跑时请使用新的调度器，或先对原调度器调用
`reset()`。

下一步取决于上一步结果的优化器（牛顿法或最小二乘迭代、线搜索）则每次调用评估一个设计：
[评估适配器](evaluation-adapter.md)（`os_optics_kit.study.evaluation_adapter`）把一个 Project 变成以具名、有界的
变量为自变量的函数，返回目标与约束的定长残差向量，以及其背后的每个数值、裕量和原因。只把相互独立的批次交给
执行器。

## 会话评估器与保留的运行

默认情况下，每个样本是一次完整的引擎运行（`run_optical_project`），写入 `samples/<id>/run`：即评估器
`run_project`。在 `sweep`、`sensitivity`、`tolerance` 和 `study candidates` 上加 `--evaluator session`（与
`--plan-only` 同用时，`study run` 随后沿用它），则改为每个工作进程使用一个引擎 `EvaluationSession` 评估样本，
并且只向它请求需求结论所需的内容：

```bash
os-optics-kit sweep sweep.json --base project.json --out study --evaluator session
os-optics-kit sweep sweep.json --base project.json --out study --evaluator session --keep-runs best
os-optics project verify study/samples/s0002/run      # 最佳样本保留的运行
```

下文先说明默认会话行为。若要控制额外计算量，可[限制自动扩算](#限制自动扩算)。

- **计算什么。** 输出 `requirements` 和 `solid_check`（设计声明了功率额定值时再加 `surface_exposures`）：各目标的
  数值与评定、模型适用范围以及光学实体检查。引擎报告为 `CAPABILITY_NOT_COMPUTED` 的目标会让同一次评估先扩展
  `plane_bounds`，再扩展为全部计算（`complete`）；记录在 `evaluation.extended` 中列出这些扩展。其余能力都不计算：
  记录的 `evaluation.not_computed` 列出它们（通常为 `power_ledger`、`untraced_light`、`plane_bounds`、
  `beam_pairs`、`record`、`view`），`summary.json` 中的 `evaluation` 块给出其并集及其含义。会话样本没有 `run/`
  目录、光线数据、单次运行的图，也不能 `project verify`。
- **同样的记录。** 记录与运行的记录经由同一摘要构建（`summarize_results`，再 `sample_from_summary`），其 Project、
  输入和引擎构建哈希取自评估的标识，因此与运行的相同。它的 `result_hash` 是选择性结果的哈希，而不是完整运行的
  哈希。表格列 `result_hash`、`run_dir`、`seconds` 和 `execution`（及其 `compensated:*` 形式）以及
  `budgets_exhausted` 和 `observation_power_states` 取决于评估器。跳过 `plane_bounds` 的会话即使达成了
  几何目标，观测面功率也可能为 `NOT_COMPUTED`。其他各列、结果计数和分析都相同。
  `budgets_exhausted` 只列出已计算部分耗尽的
  预算：在 `run_project` 下只有 `evaluation.not_computed` 中的某项能力耗尽了某个预算时（例如未追迹光的探测停在
  `max_trace_steps`），会话的单元格为空，这并不说明该预算的情况。`execution_outcome` 相同，因为只有在两种评估器
  都计算的主追迹耗尽预算时，执行才是 `PARTIAL`。目标的平面功率上界 `power_upper_bound_W`（在记录和
  `summary.json` 中）在 `session` 下为 null，除非计算了 `plane_bounds`。
  `python scripts/check_session_parity.py --out DIR` 对案例库中每个基于需求的研究规格按精确相等检查这一点（耗尽的
  预算在记录上比较，不含只由未计算能力耗尽的预算），`--aspheric-tolerance` 运行
  `tests/data/tolerance_aspheric_64.json`。
- **安全回退。** 光学实体无效的设计（例如透镜重叠）按 `run_project` 的方式评估，但不写出运行：记录是同样的
  `RUN_REFUSED` 拒绝，其 `evaluation.fallback` 为 `run_optical_project`。被拒绝的 Project、因时间或内存限制而
  停止以及 Ctrl-C，得到与 `run_project` 相同的形式（`PROJECT_REFUSED`、`RUN_STOPPED`、退出码 130）。意外的
  引擎异常记录为 `ENGINE_EXCEPTION`，该工作进程随后新建会话；因内存限制停止时也如此。
- **每个研究一种评估器。** 评估器模式是研究标识的一部分。未给出 `--evaluator` 时，`study run` 和带 `--resume`
  的规划命令使用记录的模式，并拒绝另一种（`STUDY_IDENTITY_CHANGED`，附 `saved_evaluator` 和
  `given_evaluator`）：两者的记录不可互换。要更换，请用 `--overwrite` 重新规划。`run_project` 研究的文件不变。

`--keep-runs none|failed|best|all` 在会话研究执行之后，用 `run_project` 为选中的样本生成完整且经过校验的运行，
在命令自身的进程中逐个进行：`none`（默认）不保留；`failed` 选结果为 `FAIL`、`OUT_OF_MODEL` 或 `UNKNOWN` 的样本；
`best` 选扫描的最佳样本，或灵敏度、公差研究的标称样本 `s0000`（候选研究没有最佳样本，拒绝该规则）；`all` 选
每个已完成的样本。每个保留的运行都按 `os-optics project verify` 的方式读回，并与会话记录比较：记录保留自己的
数值，并增加 `run_dir` 和 `kept_run`（`result_hash`、`verified`、`agrees`、前若干条 `differences`、`seconds`；
运行被拒绝或停止时为 `state` `FAILED` 及其 `error`）。`study.json` 的 `kept_runs` 统计它们（`agree`、
`disagree`、`failed`）。续跑时会重新检查保留的运行：不再通过校验或不是记录所指的运行会重新生成（日志中为
`kept_run_replaced`），通过的保留（`kept_run_reused`），更窄的规则会删除不再选中的运行。`run_project` 自己
写出每个运行：它只接受 `--keep-runs all`（否则为 `BAD_ARGUMENT`）。

### 限制自动扩算

在规划命令中指定 `--session-scope` 即可使用会话评估器，并限制目标出现 `CAPABILITY_NOT_COMPUTED` 时
允许追加的计算。下面的 `study candidates` 示例只计算研究所需的项目。

```bash
os-optics-kit study candidates project.json --out quick-study --session-scope minimal
```

| 范围 | 目标尚无结论时允许追加的计算 |
| --- | --- |
| `minimal` | 保留当前结果和未决目标，不再扩算。 |
| `plane_bounds` | 允许计算平面功率边界，包括功率账目和未追迹光探测。 |
| `complete` | 允许先补算平面功率边界，仍有必要时才补成完整评估。 |

Python 可向研究执行函数传入 `outputs={"session_scope": "minimal"}`，或将此参数传给 `make_request`
再调用 `run_session`。各范围都保留研究的所有声明目标及其依赖，包括可能用于目标函数和约束的列，
也保留实体检查和有额定功率时的表面暴露分析。目标指标本身可能已要求计算 `plane_bounds`。
时间和内存限制依然有效。显式指定任一范围后，实体无效时直接返回此次评估的结构化错误。
另行指定的 `--keep-runs` 仍可生成完整运行。

样本的 `evaluation` 列出所选范围、涉及的能力、追加的计算和未计算的能力。
每次完成评估或扩算后，`evaluation.steps` 会分别列出本次执行的计算和复用的结果。
`unresolved_targets` 列出仍因缺少计算而未决的目标。执行完成的样本也可能得到 `UNKNOWN`，
完整运行补齐证据后可能给出不同结论。摘要列出这些未决目标 ID 的并集。
`study run` 直接使用保存的请求。带 `--resume` 的规划命令省略范围时沿用之前的选择。
更改范围会更新相关请求的哈希并重新计算这些样本。

在一台共享的 Linux 服务器上测量（16 个逻辑 CPU，同时运行着其他任务：给出 1 分钟平均负载），os-optics 0.15.0，
目录发布版 2026-10-28.1。扩束器扫描（12 个样本，`cases/beam-expander/studies/beam_expander_l2_sweep.json`，
基于交换 L2 后的设计，`--workers 1`）用两种评估器交替各运行 `sweep` 命令五轮；数值为中位数：

| 评估器 | 命令总时间 s | 执行 s | `timing.run_s` 中位数 | 研究目录 | 负载 |
| --- | --- | --- | --- | --- | --- |
| `run_project` | 6.92 | 3.14 | 0.255 s | 7.3 MB | 19-37 |
| `session` | 5.10 | 1.42 | 0.108 s | 0.18 MB | 19-37 |

使用 os-optics 0.15.0 时，会话评估每个样本快 2.4 倍，执行步骤快 2.2 倍；命令总时间还包括启动 Python、导入引擎、
检查目录和汇总，快 1.4 倍。0.15.0 之后的引擎改动使会话比这更快。使用 os-optics 0.15.0 时，
`python scripts/check_session_parity.py` 运行一次（负载 20-34；公差规格取 8 个样本）的执行时间从快
1.2 倍（`tolerance_expander_refocus.json`，7.3 s 对 8.9 s）到快 5.5 倍（`sensitivity_imaging.json`，3.5 s 对
19.5 s）不等，13 个规格的结果全部相同。
在 os-optics 0.15.0 上，非球面公差研究 `tests/data/tolerance_aspheric_64.json`（64 个样本加标称样本，九个光斑
目标）用 `session` 运行，一个工作进程执行 281 s，四个工作进程 142 s，所有目标值均为精确值；当时机器繁忙（负载
31-65，单进程命令只得到 46 % 的 CPU），因此这些不是空闲机器上的时间。在 os-optics 0.15.0 上，该透镜的一次完整
`run_project` 运行耗时 364 s（负载 8-19），其中 361 s 用于未追迹光分析。

节省的是完整运行中需求不读取的部分（在这些设计上是未追迹光分析、功率账目和运行文件），因此取决于设计：请用两种
评估器各测一次试验。保留一个运行的代价是一次完整运行。

## 何时值得并行

工作进程只付出一次启动开销（创建进程并导入引擎）。下表是在有 12 个逻辑 CPU 的 Windows 台式机上，以
os-optics 0.13.0 运行 `python scripts/bench_study.py --workers 1,2,4 --samples 48` 的结果，每个工作进程数
各运行一次：

| 设计（48 个样本） | 工作进程 | 命令总时间 s | 执行 s | 样本/s | 加速比 | 工作进程启动 s | 峰值内存 MiB | 结果相同 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 扩束器，3 个薄透镜（0.20 s/样本） | 1 | 13.63 | 9.56 | 5.02 | 1.0 | - | 157 | 是 |
| | 2 | 12.58 | 8.59 | 5.59 | 1.11 | 3.19-3.21 | 443 | 是 |
| | 4 | 11.12 | 7.16 | 6.71 | 1.34 | 3.41-3.52 | 731 | 是 |
| 中继系统，12 个薄透镜、13 个平面（0.43 s/样本） | 1 | 24.83 | 20.45 | 2.35 | 1.0 | - | 168 | 是 |
| | 2 | 19.43 | 15.05 | 3.19 | 1.36 | 3.31-3.40 | 465 | 是 |
| | 4 | 15.15 | 10.89 | 4.41 | 1.88 | 3.46-3.57 | 768 | 是 |

“命令总时间”包括启动 Python 并在命令自身进程中导入引擎（约 4 s）；加速比按执行时间计算。每个工作进程
增加 3.2-3.6 s 启动时间和 143-150 MiB 内存。启动之后，两个工作进程时每个进程的单样本速度约为串行的 90 %，
四个时约为三分之二。几十个亚秒级样本的研究收益有限；样本越重、研究越大，收益越明显。各工作进程数下的
结果完全相同。

先运行一个小规模试验（对两个设计运行 `study candidates`，查看每条记录的 `timing.run_s` 和
`timing.phase_seconds`），再决定工作进程数；`os-optics-kit study bench` 可在当前机器上测量（工作进程数
1、2、4，不超过其逻辑 CPU 数）。
