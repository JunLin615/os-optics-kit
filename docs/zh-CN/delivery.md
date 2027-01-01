# 交付和回放设计组合

[os-optics-kit](../../README.zh-CN.md) · [English](../en/delivery.md) · 简体中文

用 `node portfolio` 为同一需求保留一组完整的原生 Project。单人设计时可以关闭团队工具。
[设计树](design-tree.md)保留各备选方案、来源案例及其祖先。当前成员完全由树中的有序记录
`delivery.json` 决定。添加标记、切换方案、占满槽位或编辑组合都不会结束运行。

## 保留一组可编辑的设计

从任意设计开始，随后添加、替换或移除。不需要其他设置。

```sh
os-optics-kit node commit cases/achromatic-imaging/project.json --workspace run-set
os-optics-kit node portfolio init HEAD --workspace run-set
os-optics-kit node portfolio list --workspace run-set
os-optics-kit node portfolio export --out run-set/designs --projects --workspace run-set
```

`init` 的各选项相互独立，仅宿主计量需要同时给出预算：

| 选项 | 作用 |
| --- | --- |
| `--capacity N` | 在用设计的数量上限。默认不限 |
| `--budget-us N` | 光学 CPU 预算及其百分比截点。此后每次编辑都要给出 `--spent-us`，由主机计量时除外。默认不设 |
| `--host ID --meter host` | 对该预算[独立计量](#接入宿主或团队) |
| `--arm`、`--public` | [团队权限与评审](#接入宿主或团队)。默认单人设计 |
| `--task NAME` | 记录中的简短名称。默认 `delivery` |

未设预算时，`export` 可随时写出在用的设计。百分比没有参照，因此 `snapshots` 为空。
以下各节的例子都设有预算。

不设宿主或团队时只有一位设计者，不论由哪个会话操作。任何会话都可以读取和编辑这组设计，记录中会注明是哪一个。
这组设计不限制其他命令。使用 `--host`、`--arm B1` 或 `--arm Full` 后，才区分操作者并隔离评审。

### 恢复开发版本的历史导出

如果 `list` 和记录回放成功，但 `export` 报 `PROJECT_CHANGED` 并提示物理键不一致，请核对创建组合时的版本。
[#436](https://github.com/JunLin615/os-optics-kit/pull/436) 之前的部分开发版本把导入损失说明计入物理键。
即使组合里只有一个未改动的导入处方，新版本也可能拒绝导出。回放验证历史记录，导出还会核对恢复出的 Project。

保留原工作区，在副本中使用创建组合时的 Kit、Engine 提交和同一目录版本，导出到新目录。
一并保留原成员关系、交付记录、来源声明及测量引用。不要改写物理键或合并历史条目。
若原环境不可用或仍未通过验证，请保留拒绝结果，排查输入差异。

## 从一个可移除的初始设计开始

在已安装 Kit 和 Engine 的源码工作区中选一个新目录。这个例子用两个槽位和一秒**示例**
光学 CPU 预算。起始版本号为零，初始设计占一个槽位。

```sh
os-optics-kit node commit cases/achromatic-imaging/project.json --workspace run-delivery
os-optics-kit node portfolio init HEAD --task example --capacity 2 --budget-us 1000000 --workspace run-delivery
os-optics-kit node portfolio list --workspace run-delivery
```

继续在 Python 中运行同一个例子。将探测器平移 0.01 mm，移除并恢复原始设计，随后提前结束。
这里的 CPU 读数由调用方给出。

```python
from pathlib import Path
from os_optics_kit import tree, workflow_common as wc
from os_optics_kit.delivery import Portfolio, replay

folder = Path("run-delivery")
p = Portfolio(workspace=folder)
seed = p.list()["keys"][0]
doc = wc.read_json("cases/achromatic-imaging/project.json")
doc["observations"][0]["pose"]["position_mm"][0] += 0.01
file = wc.write_json(folder / "candidate.json", doc)
node = tree.commit(file, workspace=folder)["node_id"]
added = p.add(node, expect=0, spent_us=200000)
p.remove(seed, expect=1, spent_us=500000)
p.restore(seed, expect=2, spent_us=600000)
p.close(expect=3, spent_us=700000)
out = p.export(folder / "closed", projects=True)
view = replay(wc.read_json(folder / "closed/ledger.json"), head=out["head"])
assert view["snapshots"]["50"]["keys"] == added["after"][1:]
assert len(view["snapshots"]["100"]["keys"]) == 2
```

```sh
os-optics-kit node portfolio snapshot --cuts 25 50 75 100 --workspace run-delivery
os-optics-kit node portfolio replay run-delivery/closed/ledger.json
```

| `node portfolio` 的子命令 | 效果 |
| --- | --- |
| `list` | 显示当前版本号、在用的 `keys` 及其成员、历史键、任务、岗位和计量信息 |
| `add REF` | 解析节点、方案或 `HEAD`，追加一个不同的处方 |
| `remove KEY` | 从当前组合移除，历史中仍可恢复 |
| `replace KEY REF` | 在同一个事务内替换一个槽位，满员时也可执行 |
| `restore KEY` | 验证并追加一个曾经交付的设计 |
| `close` | 调用和获准的工作结束后关闭交付 |
| `snapshot --cuts 25 50 75 100` | 保留零点的原始设计，按各预算百分比选取当时最近的有效版本 |
| `export --out DIR --projects` | 在新目录中分别写入记录、供分析的成员关系和处方队列。设有预算时须先关闭 |

初始化后的每次编辑和关闭都要给出 `--expect REVISION`。设有预算时还要给出
`--spent-us CUMULATIVE_CPU`，单位为整数微秒。由主机计量时省略它：账本采用主机凭据的读数，运行中的作业可能在两条命令之间使其增加。与该读数不同的值会被拒绝。沿用同一个 `--workspace` 和可选的 `--requirement`。区分操作者时，仅设计者或负责人可以编辑。
树锁将解析和发布串行化。收到 `REVISION_CHANGED` 后重新读取 `list`。被拒的操作返回退出码 4
和错误码，已经入账时还会返回事件 ID。拒绝不改变成员或版本号。同一 CPU 读数按成功提交的顺序
取最后一项。零点始终使用最初发放的设计。运行中，CPU 读数越过截点之前该截点为未知（`keys: null`），
因为相同读数下仍可能有新的编辑。已知空集为 `keys: []`。提前结束后沿用最后有效状态。
选择设计时的读数必须低于预算。没有宿主时，`close` 接受超出预算的真实最终读数：
`spent_us` 保留该读数，`stop_spent` 按原预算截取成员。

物理身份涵盖玻璃、孔径、光阑、传感器、位姿和配置等信息。改文件名、修改目标或将位姿四元数整体取反
都无法占用第二个槽位。更换局部 ID、调整列表顺序、加入未使用的定义或写出引擎默认值也不行。
只有一种顺序有意义：采用 `FLOAT_BY_STOP` 或 `IMAGE_F_NUMBER` 时，引擎按列出的顺序追迹光学元件。
Project 保留目录数据的来源。仅修改数值的确定方式不会改变物理身份。
同一折射镜组通过不同格式导入时，即使声明的模型有效波段不同，也只占一个槽位。
测量仍受各模型的有效波段限制。材料和镀膜数据参与物理身份的计算。
模型的 `approximations` 列表也参与计算：它声明镜头按什么模型仿真，引擎会根据其中一项把玻璃边缘作为不透光边框追迹。
修改其他内容时请保持该列表不变。
将固定的目录版本、原始许可证和必要的声明随节点保存。所有配置都要能由引擎展开，资源校验必须一致。
设计树回收时保留交付节点及其祖先。可以检出历史中的原生 Project，编辑后再提交新节点。

## 接入宿主或团队

初始化时选择 `--arm B0`（默认）、`B1` 或 `Full`。
[FAREMA 进程设置](farema.md)在整个运行期间保持生效。原有 L0–L3 预设的含义不变。
各组使用同样的光学操作。

| 组别 | 权限 |
| --- | --- |
| B0 | 一个 `designer`，同一时刻只允许一个推理调用，数值作业可以并行 |
| B1 | `lead`、`lens-designer`、`imaging-optimizer` 和 `assembly-verifier` 共享历史，每岗同一时刻只有一个在任实例 |
| Full | 从同样的四个岗位开始，负责人可增设岗位、重新分配任务，并按需邀请光学和任务评审 |

宿主外的 `--instance` 默认为 `local`。绑定后以 `DSH_SESSION_ID` 为准。
使用 `node portfolio event OP --data JSON` 或 `p.event(op, data, causes=(event_id,))`。
输入内联 JSON、不携带业务含义的 ID 和先前已接受的 `--cause ID`。登记候选设计时加
`--ref REF`。选择设计时可引用该候选事件。回放中的替换操作同时给出新设计的 `key` 和被替换的
`replaced` 键。

当前需求已有团队交付或由宿主计量的交付时，宿主会话必须在其中担任设计岗位。评审只能使用自己的评审包，
计量宿主只能登记自己的事件，其他会话无权操作。这些会话的其他 Kit 命令都会被拒绝，交付结束后也是如此。
要做别的工作，可将会话绑定到另一个需求，或先在宿主会话之外运行一次 `requirement use` 或 `requirement new`。
从其他需求查看时，`requirement list` 和查看器仍会列出这项交付的名称，但不显示内容。
查看器不会因此在该交付中登记访问尝试，已经打开的树会继续显示。
查看器和 `live case list` 不列出这项交付的实时运行，`live case show`、`live case current`、`live case style` 和
`live run --case` 会拒绝访问。查看器按启动它的会话的权限显示内容，任何拿到地址的人都能看到，
因此不要把设计者的查看器地址交给评审。
设计者把初始化时得到的 `run_id` 交给计量宿主。

- `assign` 需要 `post`、`previous`（首次任命时为 null）和全新的 `instance`。
  `delegate` 和 `reassign` 使用 `task_id` 和 `post`。在 Full 中，负责人可以在新岗位首次 `assign` 之前就把任务交给它。`finish-task` 指明尚未完成的任务。
  实例更替时任务随岗位保留，运行 ID、预算和消耗延续。更替前先结束在途推理调用。
- `call-start` 使用 `call`、`model`、`started_us`，可选 `task_id` 和 `inputs`（已见输入的摘要）。
  `call-end` 使用 `call`、`ended_us` 和 `provider_us`，缺少供应方时间时填 null。
  团队共用四个槽位，包含评审。统一使用同一单调时钟，按开始时间登记。
  在观测和决策中写出当前 `call`。调用结束时间不能早于其使用的最后一个结果可用的时间。
- 将 `decision` 关联到初始化或已见的观测，将 `job` 关联到决策，`observe` 关联到成功回执，
  再用观测引出新的 `decision`。作业包含 `job`、`kind`、`input_sha256` 和可选的 `revises`。
  将 `candidate` 关联到观测或决策。早先的作业可能在新决策时仍未结束，设计也可能稍后才被选入。
  系统不会根据时间相邻关系补写因果链。

实测时在初始化阶段单独指定 `--host ID --meter host`。此模式要求宿主在每次组合操作时
绑定 `DSH_SESSION_ID`，包括初始化和导出。仅输入实例名不能获得宿主权限。
设计者关闭组合前，宿主需提交调度状态已知、没有待处理工作的 `boundary`。
用 `--meter synthetic` 标记模拟宿主演练。
默认的手动模式没有独立计量。只有指定宿主可以提交 `receipt`，其中包含值为真的 `verified`、
`run_id`、`job`、`input_sha256`、`attempt`、唯一的 `execution`、`started_us`、累计的
`user_us`、`system_us`、`wall_us` 和 `status`。状态为 `running` 时还可以提供内部步号
`step`。仅最终回执可发布结果哈希，成功的 `succeeded` 回执需要 `result_sha256`。
每次执行都使用同一单调时钟。各自独立的作业可以重叠。依赖前一次尝试或已观察结果的作业，
开始时间不得早于相应执行的结束时间。按用户态和内核态 CPU 的增量记账一次，
包括失败、取消和外部作业。发出 `cancel` 后等待最终对账。已完成对账（`reconciled` 为真）且没有
结果的 `transient` 回执可以触发一次 `retry`。使用新的执行 ID，保留作业及输入。
单独运行 `study budget --delivery DIR/ledger.json`，避免与按工作进程估计的开销重复计费。

宿主 `signal` 的传输 ID 与逻辑动作 ID 分开，重复镜像只计一次。分别记录公开请求、含发送方的回复、
阻塞、解除阻塞、队列变化、自动继续和最终输出。内部消息不记录文本。`boundary` 按优先顺序给出
布尔值或 null 的 `fatal`、`hard`、`pending`、`authority_ended`、`waiting` 和 `returned`。
等待用户需要已有的用户请求。证据不足时保留未知。首次停止后锁定选择，迟到的回执仍增加 CPU。
`stop_spent` 不超过预算，`spent_us` 保留全部超支。如果停止时调度器还未完成对账，
宿主在作业和调用全部结束后发送 `settle` 和 `{"pending":false}`，保留首次停止条件和当时成员。
回放按原预算的每个百分点评估已有读数，
区分精确读数、两次读数夹出的区间和缺失值。`interval_counts` 汇总覆盖情况，
`cpu_intervals` 的每一项都指明边界事件及其 CPU 读数。只有精确匹配时才给出执行 ID 或已记录的内部步号。

## 可选评审与独立评估

初始化时用 `--public` 给出 `brief` 和 `constraints`。在 Full 组，`invite` 指定新 `instance`、
`review` 和 `kind`。光学评审可查看冻结的技术历史，仍在运行的作业只保留最近一次读数。
任务评审邀请还会冻结 `rules`、`explanations`、
`rank`（所有含测量值的回执 ID 的顺序）和当时的消耗。占用共享推理槽位后，用 `review`、
`stage` 为 `initial`、`fresh` 为真请求 `packet`。宿主绑定的评审使用 `DSH_OSO_CONTEXT=fresh`。
任务评审第一阶段只收到原始公开输入和以中性代号标注的数值读数。提交 `judgment` 时给出相同的评审、
阶段、`delivery_sha256`、`verdict`（`accept`、`reject` 或 `unknown`）和公开的 `finding`。
首次判断不可修改。封存后才可请求 `disclosure` 并提交第二次判断。材料摘要标识实际交付的内容。
迟到结果单列。负责人可在决策中引用判断。整个运行也可以没有评审。

分析方的 `ledger.json` 和 `membership.json` 仅供内部使用。将末尾摘要另存，用 `replay --head HASH`
检测截尾。所有工作区关闭后，仅将完成审查的 `prescriptions/` 提供给评估方。导出替换顺序光学零件的
标识并移除目标。附着式探测器、外部图案、涂层和需要手动处理引用的配置会被拒绝。
移交前检查材料文字和声明。仅在任务、材料、软件、批次、设置和补偿规则都相同时去重。
将[独立测量](imaging-study.md)按各截点自己的成员关系重新关联。并集只用于调度。

宿主负责验证身份、隔离文件和全新上下文、计量实际进程并审查公开证据。排除凭据、私有推理和无关的个人数据。
哈希链仅能检查一致性，无法认证宿主。[交付演练](../../scripts/delivery_replay.py)使用真实 Project、
模拟回执和模拟光学标签。可选的外部参考适配器将评分留给独立评估方。

## 演练 20 个名额的交付

在源码工作区中，将 `ENGINE_SHA` 设为已安装的本地 Engine wheel 所用的提交号。
将 `FAREMA_FIG2` 设为独立参考实现 `reference/fig2` 的可信本地副本目录
（参考选项会执行其中的 `scoring.py`）。单独运行 Kit 时省略 `--reference` 及其路径。

```sh
python -B scripts/delivery_replay.py --interface process --out run-rehearsal \
  --reference "$FAREMA_FIG2" --engine-revision "$ENGINE_SHA"
os-optics-kit study budget --delivery run-rehearsal/closed/ledger.json
```

[版本化示例](../farema/delivery-v0.3.json)从一个种子开始，填满 20 个名额，满额时原子替换，
拒绝过期修订，移除再恢复一个成员，最终只保留另一支镜头并结束。私有原始回执表明，
原有 1000000 CPU µs 中已用 700000。0%、50% 和 100% 三个截面应分别有 1、20 和 1 个成员。
按示例的 52/128 门槛，独立参考实现在半程观察到稳健交付，结束时的镜头通过 51 次，
只有标称成功，相对种子的有符号变化为负。使用 `--interface python` 可通过 API 做同一演练。

`--example docs/farema/delivery-v0.4.json` 运行[十个名额的示例](../farema/delivery-v0.4.json)。其中的编辑步骤和每个截点
应保留的名称都写成数据。先撤下种子，因此 10% 处已知为空集（`keys: []`），读数尚未越过的截点则保持未知（`keys: null`）。
满额时拒绝第十一个设计，但接受替换。种子移除后再恢复，50% 处保留的设计随后被替换，只计入 50%。
运行在 70% 处结束，最后的十个设计成为 100% 处的结果。
这些参考结果仅来自合成标签，不能证明光学合格。

## 在 POSIX 上检查子进程 CPU 与取消操作

```sh
python -B scripts/delivery_meter_probe.py --out run-meter --engine-revision "$ENGINE_SHA"
os-optics-kit study budget --delivery run-meter/closed/ledger.json
```

独立的[计量示例](../../scripts/delivery_meter_probe.py)依次启动两个 Engine 进程，通过 `RUSAGE_CHILDREN`
测得每个子进程带来的用户态和内核态时间增量。该进程不能同时运行其他子进程。
第一个返回约 22.27486 mm 的有效焦距。第二个计算后停在检查点。此时模拟宿主记录一条被拦截的用户请求，
并给出中性回复。示例在结果发布前取消第二个子进程，两次执行都计费。预期有一条请求、零条用户回复、
一次被拒绝的评审者写入，负责人换人后余额不变。账本将宿主标为 `synthetic`，测量仅涵盖这两个本地子进程。

## 显式分工与执行开销

给 `node portfolio init --assignment` 传入内联 JSON 对象，或给 `Portfolio.init(assignment=...)` 传入字典。
省略时仍用原有预设。以下固定团队搭配 `--arm B1`。

```json
{"schema":"os-optics.assignment.v1","roster":"fixed","execution":"posts","reviews":["optical","mission"],"secretary":true}
```

单人配置 `single` 需要 B0，执行权为 `owner`，无评审和秘书。固定团队 `fixed`（B1）和灵活团队
`flexible`（Full）均可指定 `executor` 并委派任务。只有灵活团队能新增岗位或转派任务。
执行岗位提交作业时须提供自己仍在负责的 `task_id`。执行权为 `posts` 时，负责人可查阅证据、
选择已有节点和结束交付。设为 `owner` 时负责人还能执行作业。两类评审可分别开关。
可选的 `secretary` 岗位能提交 `record` 事件，写入 `kind`（`brief`、`decisions` 或 `open_items`）
和所存记录的 `sha256`，无权提交数值作业。已设置的进程控制须与分工一致。关闭宿主的自动提醒。
宿主仍须绑定会话并限制 shell、脚本、文件和直接调用 Engine 的权限。账本检查收到的操作。
在回放中对照 `assignment` 与 `capabilities`，查看获准或拒绝的事件。

`job.attribution` 为可选对象，记录触发动作编号 `action`、`origin`（`team`、`host` 或 `automatic`）
以及 `operation`（`nominal`、`search`、`edit`、`dfx`、`tolerance-sampling`、`tolerance-evaluation`、
`report`、`mixed` 或 `other`）。若已知，写入实际输入的 `design_sha256` 与 `parent_job`。
父作业关联仅用于独立计费的作业。已计入总额的子进程不再提交回执。最终回执可用 `exclusive_us`
按单项操作列出互不重叠的 CPU 开销。无法拆分的混合作业填 `mixed`。已知的单项操作默认使用
最终总额，也可明确给出份额。成功回执可用 `evidence` 记录 `evaluated`（全部结果）、`passed`、
`unknown` 和可选的 `sample_set_sha256`、`conditions_sha256`。这些观测值不设验收门槛。

有显式分工或作业标注时，回放在 `attribution` 中按执行逐行列出开销，包括取消和重试。
只累加 `inclusive_us` 即为实际总额。每行总额分为 `exclusive_us` 和 `unattributed_us`。
运行中的作业没有结束时间。缺失的观察保留为未知。
