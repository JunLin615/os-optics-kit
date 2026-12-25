# 优化

[os-optics-kit](../../README.zh-CN.md) · [English](../en/optimize.md) · 简体中文

`os-optics-kit optimize` 在边界内细化一个 Project 的连续参数。JSON 规格给出变量（带 `"$value"` 的编辑操作）、
要推向目标值的量，以及候选设计必须满足的限值。SciPy 的有界局部求解器（信赖域反射最小二乘，或 SLSQP）选择候选设计；
引擎通过[评估适配器](evaluation-adapter.md)在同一个 `os_optics.local.EvaluationSession` 上评估每一个候选。命令把每次
计算写入历史记录，写出最佳可行 Project，并给出结果：搜索为何停止、哪些限值在制约设计、哪个视场最差。

可选的[路线策略](constraint-policy.md)标明目标和约束的来源，指定哪些项参与搜索，并记录候选入选的依据。

## 运行

示例是 [interop-optimization](../../cases/interop-optimization) 中的扩束器：移动 L2 使 532 nm 光束准直。

```bash
os-optics-kit cases copy interop-optimization --dest .
cd interop-optimization
os-optics-kit optimize studies/optimize-expander.json --out opt
os-optics-kit optimize studies/optimize-expander.json --out opt-slsqp --method slsqp
os-optics-kit optimize studies/optimize-expander-infeasible.json --out strict
```

选项：`--method trf|slsqp`、`--max-evaluations N` 与 `--workers N` 覆盖规格中的 `solver`；`--overwrite` 替换 `--out` 中上一次运行
的文件（否则目录必须是新的或空的）。SciPy 与 numpy 随 os-optics 安装。

## 规格

```json
{
  "schema": "os-optics-kit.optimize-spec", "schema_version": 1,
  "description": "Collimate the expander: move L2 along the axis",
  "project": "../project.json",
  "variables": [
    {"name": "separation", "unit": "mm", "bounds": [150, 250], "scale": 1.0,
     "ops": [{"op": "set_component_pose", "instance_id": "L2",
              "position_mm": [{"$value": {"offset": 100.0}}, 0.0, 50.0]}]}
  ],
  "objectives": [{"name": "divergence", "source": {"target": "collimated"}, "goal": 0.0, "scale": 1e-4}],
  "constraints": [{"name": "collimated", "source": {"target": "collimated"}, "maximum": 1e-3, "scale": 1e-4}],
  "solver": {"method": "trf", "max_evaluations": 120,
             "tolerances": {"ftol": 1e-12, "xtol": 1e-12, "gtol": 1e-12}, "diff_step": 1e-3}
}
```

| 字段 | 含义 |
| --- | --- |
| `project` | 基础 Project：相对规格文件的路径，或 Project 对象本身；对带配置的 Project，`configuration` 指定要优化的状态（先展平） |
| `variables[]` | `name`、`unit`、`ops`（`os-optics-kit edit` 的编辑操作，`"$value"` 为取值；`{"$value": {"offset", "scale"}}` 写入 `offset + scale * value`）、`bounds`、`nominal`（省略时从基础 Project 中这些操作写入的字段读取，`transform` 为 0）、`scale`（变量的步长单位，默认 1） |
| `objectives[]` | `name`、`source`、`goal`、`scale`、`weight`：残差为 `sqrt(weight) * (value - goal) / scale` |
| `constraints[]` | `name`、`source`、`minimum` 和/或 `maximum`、`scale`：`margin` 是到最近限值的缩放距离，在限值内为正 |
| `aggregation`、`value_use`、`imaging`、`invalid_residual` | 同评估适配器 |
| `ray_loss` | `infeasible`（默认）或 `report`：光瞳光线丢失意味着什么 |
| `active_margin` | 约束的 \|margin\| 不超过此值时视为起作用（默认 1e-3） |
| `solver` | `method`（`trf`、`slsqp`）、`max_evaluations`（默认 200）、`max_iterations`、`tolerances`（`ftol`、`xtol`、`gtol`；默认 1e-8）、`diff_step`（默认 1e-3 个变量尺度）、`difference`（`central`、`forward`）、`x_scale`（`variables`、`jac`）、`workers`（默认 1；见[并行探测](#并行探测)）、`lagged`（`sources`、`refresh_every`；见[昂贵的约束来源](#昂贵的约束来源)） |
| `verify` | 施加在最佳 Project 上做第二次检查的 `ops` 与 `imaging`（例如更密的光瞳采样），以及复现检查的 `tolerances`（`relative` 1e-9、`absolute` 1e-12） |
| `geometry` | 一份 DFX 档案（`profile`：内置名称、文件或内联；`overlays`；`process`），对入选候选按其中的壁厚与空气间隙限值给出报告（见[壁厚与空气间隙](#壁厚与空气间隙)） |

量的来源：`{"target": ID}`（声明的目标）、`{"rays": {"target": ID}}`（光斑目标的光瞳光线到达其平面的比例）、
`{"paraxial": {"components", "wavelength_nm", "quantity"}}`（引擎近轴分析的 EFL、BFL 等）、
`{"solids": {"quantity", "component", "member"}}`（光学实体检查中最薄的玻璃间隙）以及 `{"mtf": {...}}`
（MTF 下限，只能作约束）。[评估适配器](evaluation-adapter.md#量的来源)逐一说明。

编辑操作 `set_optical_model_value {model_id, path, value}` 用 JSON 指针定位声明模型中的一个数，例如
`/surfaces/1/radius_mm`、`/surfaces/0/conic` 或 `/surfaces/0/aspheric_coefficients/0`；十进制字符串仍写成字符串。
它可用于 `os-optics-kit edit` 和变量模板，省略的 `nominal` 也从它读取。

整个规格在任何计算之前检查。未知键、格式错误的来源、把 MTF 作为目标量、`trf` 配合 `sum_squares` 以外的聚合方式、
超出边界的 nominal、在 nominal 处无法施加的操作（例如 `instance_id` 拼写错误）、Project 中不存在的观察面、组件或成员、
引擎不接受的成像请求、`trf` 的三个容差全都低于机器精度，都以 `SPEC_INVALID` 拒绝，给出出错字段的 `path`（退出码 4），
并且不写任何文件；字段间不一致的
nominal 为 `NOMINAL_AMBIGUOUS`，带配置却未给出 `configuration` 的 Project 为 `CONFIGURATION_REQUIRED`，
Project 未声明的 `configuration` 为 `CONFIGURATION_UNKNOWN`。命令行用法错误为 `BAD_ARGUMENT`。

## 方法

- 求解器在缩放变量 `z = (x - start) / scale` 中工作，从 nominal 值出发。
- `trf` 是对适配器残差向量做 `scipy.optimize.least_squares(method="trf")`：先是各目标量的误差，再是每个约束的违反量
  `max(0, -margin)`，作为二次罚项。它要求 `aggregation: sum_squares`。
- `slsqp` 是对适配器目标函数做 `scipy.optimize.minimize(method="SLSQP")`，每个约束裕量 `>= 0` 作为不等式约束。
  它只使用 `ftol`。
- 导数用中心差分，步长为 `diff_step` 个变量尺度，在边界处改用单侧差分；上下界太近、两侧都放不下一步时，
  在两个边界之间取差分。每次探测都是一次引擎计算：计数、按精确的
  候选向量缓存（重复的点不再计算）、写入历史，并且从不越出边界。
- `max_evaluations` 是引擎计算次数的硬上限，起点与每次探测都计入：会超出上限的那次计算不运行。
- 可行性取自适配器：每个约束都成立，并且在 `ray_loss: infeasible` 下，没有目标量或约束读到丢失了光瞳光线的目标。
  最佳候选是目标函数最小的可行计算。
- 搜索是确定的：同一规格与引擎给出同样顺序的同样计算，与工作进程数无关。

丢失的光线。光斑 RMS（`spot_rms_mm`）只统计到达平面的光瞳光线，因此搜索可能靠渐晕把光斑变小。在默认的
`ray_loss: infeasible` 下，丢失光瞳光线的候选设计不可行。起点已经丢失光线时，命令输出会在 `start` 中列出相关读数和处理办法：请收窄光束，或设置 `ray_loss: report`，并用
`rays` 约束限制丢失，如下面的非球面示例。`rays` 的值以一条光线为台阶变化：其有限差分导数为零，或在探测点跨过台阶时
出现尖峰，因此两种求解器都无法预见这一限值。请把变量边界限定在满足该限值的起点附近。最佳候选始终只从可行的计算中选取。

起作用的约束。`trf` 把每个约束当作二次罚项，因此约束起作用时它会收敛到约束之外不远处。此时其最后一点不可行：终止原因为
`CONVERGED_INFEASIBLE`，状态为 `STOPPED`，`best` 为最佳的可行计算。最后一点与每个限值的差距在 1e-6（以约束尺度计）以内时（SLSQP 落在起作用的非线性约束上即如此），视为在限值上。预计约束会起作用时，请用 `slsqp`，或减小约束的
`scale`（罚项更陡）。

选择方法。以光斑 RMS 为目标量时，请先用 `slsqp`，光斑目标少于变量时尤其如此。`trf` 用残差的一阶导数估计曲率，因此对 14 个变量的
设计，两个光斑目标只能让它看到两个方向；`slsqp` 则由逐次的梯度累积出估计。`rays` 限值起作用时，
请用 `trf`：`slsqp` 会越过导数读作零的限值，在非球面镜头上停在起点附近。搜索停滞时，从同一起点换另一种方法重新运行，历史记录会显示哪一种走得更远。
下表为若干次计算后的最佳可行目标函数（光斑 RMS / 0.01 mm 的平方和），两种方法的起点与限值相同，os-optics 0.19.0：

| 设计 | 变量 / 光斑 | 限值 | 起点 | `trf`：40、120 次后 | `slsqp`：40、120 次后 |
| --- | --- | --- | --- | --- | --- |
| 双胶合透镜，前表面半径偏离 3 % | 4 / 3 | 无 | 17.5 | 0.0030、0.0008 | 0.0008、0.0008（109 次收敛） |
| Sonnar 长焦镜头，两个半径偏离 | 5 / 2 | `rays` | 0.347 | 0.0233、0.0135 | 0.0154、0.0124 |
| 同一镜头，所有半径可变，五个偏离 | 14 / 2 | `rays`、EFL | 1.27 | 0.120、0.0184 | 0.0245、0.0110 |
| [验证](#验证)中的非球面镜头 | 5 / 9 | `rays` 起作用，EFL、厚度 | 162 | 97.1、94.1 | 161.9、161.9 |
| 双胶合透镜，仅前表面半径与像面可变 | 2 / 3 | 无 | 17.5 | 0.00076、0.00076（64 次收敛） | 0.00084（26 次收敛） |

400 次计算后，14 个变量的搜索用 `trf` 达到 0.0115，用 `slsqp` 达到 0.00045。`x_scale: "jac"` 在前四项上对 `trf`
没有一致的改善。

## 并行探测

有限差分探测占搜索计算的大部分：n 个变量的中心差分雅可比矩阵需要 2n 次探测。`--workers N`（或 `solver.workers`，或
`optimize.run(..., workers=N)`）在工作进程上并行计算每个雅可比矩阵的探测：

```bash
os-optics-kit cases copy aspheric-lens --dest .
os-optics-kit optimize aspheric-lens/studies/optimize-aspheric.json --out opt-aspheric --workers 10
```

- 进程池有 min(N, 2n) 个进程，以 `spawn` 方式在计算起点的同时启动，每个进程使用一个数值库线程。每个工作进程从
  `DIR/spec.json` 构建一次问题与自己的引擎会话，并在整个运行中保留；发给工作进程的只有候选向量，传回的只有计算结果。
  雅可比矩阵的第 i 个探测总是在第 i mod（池大小）个工作进程上运行。起点、求解器的步以及验证都留在调用进程中。
- **结果与 N 无关。** 探测按探测顺序记录，序号与串行运行相同；重复点、缓存命中与预算的处理与不用工作进程时相同：
  预算在雅可比矩阵中途用尽时，停在同一次计算。除每次计算的 `seconds` 与计时计数外，`history.jsonl` 与
  `result.json` 对任何 N 都相同。N 是搜索的运行方式，不是计算内容，因此不写入 `spec.json` 或 `settings`。
- `counts.workers` 为 N，`counts.parallel_seconds` 为等待探测批次的墙钟时间，`counts.pool`（一个工作进程时为 null）
  描述进程池：`workers`（池大小）、`start_seconds`（从启动到看到每个工作进程就绪）、`batches`（每个雅可比矩阵批次的
  探测数与秒数；第一批包含启动时间）、`workers_detail`（每个工作进程的 `startup_s` 引擎导入、`ready_s`、`init_s` 问题
  与会话构建、`first_evaluation_s`）、`fallbacks` 与 `respawns`。
- N 超过逻辑 CPU 数时被拒绝（`BUDGET_INVALID`）。在 Python 中，`session_factory`（也用于创建工作进程的会话）以及
  `edit`、`paraxial` 函数必须是工作进程能导入的模块级函数或类（否则为 `BAD_ARGUMENT`），脚本必须用
  `if __name__ == "__main__":` 保护入口。
- 工作进程意外退出（被终止、内存不足）不会丢失探测：调用进程计算该探测，结果相同，并在下一个雅可比矩阵时重新启动该
  工作进程（`fallbacks`、`respawns`）。工作进程从 `spec.json` 得到的问题与调用进程不同时，运行停止
  （`PROBE_POOL_MISMATCH`，退出码 4）。Ctrl-C 会停止工作进程，运行以 `INTERRUPTED`（退出码 130）结束，已完成的探测
  被记录；不会留下工作进程。
- 一次探测耗时约一秒或更长时，工作进程才有收益。启动一个工作进程（spawn 与引擎导入）在轻负载机器上约需 1.5 到
  2.5 s，与起点计算重叠。扩束器的探测约 10 ms，没有收益；在 os-optics 0.15.0 上，非球面镜头的探测约 1.3 s。

在非球面镜头上测得（`studies/optimize-aspheric.json`，五个变量，每个雅可比矩阵十次探测；os-optics 0.15.0，Linux，
16 个逻辑 CPU 与其他任务共享，因此每行给出负载）。热雅可比矩阵指工作进程完成首次探测之后的雅可比矩阵。

| 测量 | 1 个工作进程 | 10 个工作进程 | 比值 | 1 分钟负载 |
| --- | --- | --- | --- | --- |
| `--max-evaluations 23` 的第二个雅可比矩阵，各两次运行 | 13.4 s、16.4 s | 5.15 s、3.90 s | 2.6×、4.2× | 21 到 34 |
| 在新探测点上的热雅可比矩阵，重复四次 | 65 到 109 s | 11.5 到 16.0 s | 5.1× 到 7.1× | 52 到 79 |
| 进程池启动（从 spawn 到每个工作进程就绪） | | 3.8 s；13.9 与 14.5 s | | 23；21 到 70 |

每次重复中工作进程的结果都与调用进程的结果相同。在高负载机器上，工作进程中的一次探测比单独运行时更慢（4 到 15 s，
单独约 1.3 s），因此比值取决于同时运行的其他任务。

## 昂贵的约束来源

雅可比矩阵的每次探测都计算每个来源。当某个来源比其他来源昂贵得多时（例如光学实体检查或 MTF 下限），规格中有两个选项
可以降低这部分开销。

**首选手段：前向差分。** `solver.difference: "forward"` 每个变量只取一次探测而不是两次，因此每个雅可比矩阵需要 n 次
探测而不是 2n 次，对所有来源都有效。代价是精度：导数误差从步长 h（`diff_step`）的 O(h²) 增大到 O(h)。响应弯曲的量
得到的斜率不够准确，求解器可能需要更多迭代，或在离最优点稍远处停止。

**滞后行**（可选）让昂贵的来源只在部分雅可比矩阵中计算：

```json
"solver": {"method": "trf", "lagged": {"sources": ["solids"], "refresh_every": 3}}
```

- 在滞后的雅可比矩阵中，探测不计算所列类型（`target`、`mtf`、`paraxial`、`solids`、`rays`）的来源，这些行沿用上一个
  完整雅可比矩阵的行；其余各行照常由探测计算。
- 第一个雅可比矩阵是完整的，此后每第 `refresh_every` 个也是完整的。取 3 时，第 0、3、6……个雅可比矩阵完整，沿用的行
  最多落后两个雅可比矩阵。`refresh_every` 必须给出；取 1 时每个雅可比矩阵都完整，搜索与不设 `lagged` 时相同。
- 起点、每一步以及求解器的最后一点都完整计算。滞后探测从不代替完整计算：步落在某个滞后探测的候选上时会重新计算。
- `best`、`closest`、`feasible_count` 与 `infeasible_reasons` 只取自完整计算，验证仍会完整地重新计算最佳 Project，
  与不设该选项时相同。
- 求解器在滞后的雅可比矩阵上收敛时，搜索从该点以一个完整的雅可比矩阵继续；从第二次这样的重新开始起，只用完整的
  雅可比矩阵。因此 `CONVERGED` 总是基于新算的导数；`counts.lagged.confirmations` 记录重新开始的次数。停止所依据的
  雅可比矩阵是其判据所用的那一个：`slsqp` 与 `trf` 的 `gtol` 停止用最后一点的雅可比矩阵，`trf` 在接受一步后的
  `ftol`/`xtol` 停止用给出该步的雅可比矩阵。各次重新开始按 `max_iterations` 自身的单位共用它（`trf` 为函数计算次数，
  `slsqp` 为迭代次数）。
- 使用 `--workers` 时，工作进程以同样方式计算滞后探测。刷新由调用进程决定，因此历史与工作进程数无关。
- 滞后探测的历史行增加 `"lagged": ["solids"]`。对这些来源，其数值、裕量、`satisfied` 与残差为 null，`feasible` 为
  null（计算出的约束不满足时为 false）。`result.json` 增加 `counts.lagged`（`sources`、`refresh_every`、开始的
  `jacobians`、`full_jacobians`、`lagged_jacobians`、`lagged_rows`、`lagged_evaluations`、`confirmations`）与
  `termination.last_jacobian_lagged`。不设该选项时这两个键都不出现，输出不变。
- 以下情况以 `SPEC_INVALID`（`path` 为 `solver.lagged...`）拒绝：所列类型没有任何目标量或约束读取；在 `slsqp` 下有
  目标量读取所列类型（SLSQP 的目标函数梯度是覆盖所有目标量的一行，因此只有约束来源可以滞后）；在 `trf` 下所有残差行
  都会滞后。

取舍：滞后的行是在更早的点上求得的导数。在量的斜率变化快的地方，求解器按过时的斜率迈步，可能需要更多迭代，或在完整
搜索能收敛的地方用尽预算；在两次刷新之间开始起作用的 MTF 下限或厚度限值是典型情形。只有滞后来源才会使其无效的探测，
按其他来源评分。

**为什么不提供在探测中跳过来源。** 跳过的来源会使其雅可比矩阵行为零。SLSQP 会把该约束线性化为平坦并直接越过它，
`trf` 看不到其罚项的梯度。这与[方法](#方法)中 `rays` 限值所述的失败相同。滞后保留真实的梯度，只是较旧。

在非球面镜头上测得（`studies/optimize-aspheric.json` 加 `"lagged": {"sources": ["solids"], ...}`，`trf`，一个工作进程；
Linux，16 个逻辑 CPU 与其他任务大量共享，1 分钟负载 54 到 105，每个进程约得到四分之一个 CPU）。每行的各组同时运行，
因此负载相同；CPU 为进程的用户与系统时间，受负载的干扰小于墙钟时间。

| 运行 | 滞后计算 | 墙钟时间变化 | CPU 时间变化 |
| --- | --- | --- | --- |
| 单次探测，完整与 `skip: solids` 交替 30 对（os-optics 0.15.0） | | −14 %（中位数） | −18 %（中位数），−23 %（平均） |
| `--max-evaluations 23`，`refresh_every` 3，三次运行（os-optics 0.15.0） | 23 次中 10 次 | −9.9 %、+1.0 %、−3.8 % | −7.7 %、−6.2 %、−5.2 % |
| `--max-evaluations 23`，`refresh_every` 3，两次运行（引擎 main） | 23 次中 10 次 | −1.7 %、−9.1 % | −7.9 %、−8.3 % |
| 规格自身的 150 次计算，`refresh_every` 3，两次运行（os-optics 0.15.0） | 150 次中 80 次 | −12.0 %、−10.2 % | −9.6 %、−8.5 % |
| 规格自身的 150 次计算，`refresh_every` 8，两次运行（os-optics 0.15.0） | 150 次中 109 次 | −13.8 %、−12.0 % | −13.3 %、−11.5 % |

在这里，滞后光学实体检查约节省一次探测的五分之一，且只有滞后的探测能节省，因此整次运行约节省 5 % 到 14 %，达不到
四分之一。滞后探测计算出的数值与完整探测相同，哈希也相同。每次滞后运行的最佳设计都是完整计算，均为
`REPRODUCED`，在更密采样下仍可行；150 次计算时其目标函数为 94.14，不滞后时为 94.09。

## 读取结果

| 状态 | 退出码 | 含义 |
| --- | --- | --- |
| `CONVERGED` | 0 | 求解器在可行点上达到容差（`termination.solver_index`） |
| `NO_FEASIBLE` | 1 | 没有可行的候选：不写 `best-project.json`；给出 `closest`，`history.jsonl` 中有每个裕量 |
| `STOPPED` | 2 | 预算、迭代上限、求解器停止，或在不可行点上收敛，存在可行的最佳设计 |
| `INTERRUPTED` | 130 | Ctrl-C；保留已写出的文件 |

属于某个需求的 Project 完成优化后，在设计树中记为一个节点，保存最佳 Project 和 `result.json`：命令的输出在 `node`
下给出它（[完成的运行自动成为节点](design-tree.md#完成的运行自动成为节点)）。

`--out` 中有 `spec.json`（实际运行的规格：补全默认值，内联基础 Project，可单独再次运行）、`history.jsonl`（每次
引擎计算一行：`index`、`role`（`start`、`step`、`jacobian`）、`candidate`、目标函数、数值、裕量、`infeasible`、
`rays_lost`、`reason`、`seconds`、标识哈希，[滞后探测](#昂贵的约束来源)还有 `lagged`）、`result.json` 与
`best-project.json`。`result.json`（schema
`os-optics-kit.optimize` v1）：

- `termination`：`reason`（`CONVERGED`、`CONVERGED_INFEASIBLE`、`BUDGET_EXHAUSTED`、`ITERATION_LIMIT`、
  `SOLVER_STOPPED`、`INTERRUPTED`）、求解器的消息与状态、其最后一点（`solver_x`）及该点的计算序号（`solver_index`），
  设置 `solver.lagged` 时还有求解器停止所依据的雅可比矩阵是否滞后（`last_jacobian_lagged`）；
- `counts`：`evaluations`（按角色）、`cache_hits`、`iterations`（预算在求解器返回前终止搜索时为 null）、`seconds`、
  `verification_evaluations`、`workers`、`parallel_seconds`、`pool`（[并行探测](#并行探测)），设置
  `solver.lagged` 时还有 `lagged`；
- `variables`：每个 nominal 及其读取来源（`given`、`base`、`default`）；
- `best` 与 `start`：候选、目标函数、每个目标量与约束的数值、裕量、`active` 及其 `conditions`（目标、平面、光源、
  波长、量、起决定作用的间隙）、`active_constraints`、`worst_residual`、`ray_loss`、标识；没有可行设计时由 `closest`
  代替 `best`；
- `feasible_count`、`infeasible_reasons`（`CONSTRAINT_VIOLATED`、`RAYS_LOST`、无效候选的原因码；设置
  `solver.lagged` 时只计完整计算）；
- `verification`：`reproduction` 在新会话中评估写出的 `best-project.json`，比较每个数值、裕量与残差（`REPRODUCED`
  或 `MISMATCH`）；`dense` 施加 `verify` 的操作与成像设置后再评估一次，列出每个数值的前后值以及可行性是否改变；
- `identity`：引擎版本与构建、目录、基础 Project 哈希、`start_reproduces_base`、规格摘要。

### 壁厚与空气间隙

中心与边缘厚度都正常时，两者之间仍可能有一处两个曲面几乎相碰；两片透镜顶点分开时，边缘也可能已经贴近。
`best.geometry` 在最佳 Project 上测量这两种情况：每个玻璃元件的最小厚度，以及相邻透镜与反射镜之间的最小间隙，
倾斜、偏心和折叠的布局也包括在内（[测量方法](dfx.md#壁厚与空气间隙)）。使用 `robust` 时，每个直接复核的候选在 `robust.reviews[]` 中也有同样的记录。检查只在
入选候选上运行，不在每个搜索步运行，而且**只作报告**：无论发现什么，排序、状态、退出码和 `best-project.json` 都不变。
要让厚度引导搜索，请使用 `solids` 约束或[策略](constraint-policy.md)规则。

- `status` 取各发现项中最差者：

| 状态 | 含义 |
| --- | --- |
| `GEOMETRY_ERROR` | 曲面交叉、两个实体占用同一空间，或面形没有定义：零件无法存在 |
| `UNRESOLVED` | 未判定：搜索不支持的面形、过近而无法与接触区分的间隙、无法判定的限值；检查无法运行时带 `error` |
| `LIMIT_NOT_MET` | 几何有效，但未满足所给档案的限值；`limits` 给出规则、限值及其策略 |
| `WARNING` | 引擎给出警告（`KNIFE_EDGE`），或两个实体接触 |
| `OK` | 以上都没有；未给档案时，这不说明可制造性 |

- `findings`：所有不是 `OK` 的对象，含 `element_ids`、`surface_ids`、`location` 处的 `minimum_mm`（到轴的半径；
  `VERTEX`、`INTERIOR` 或 `RIM`）、间隙两端的 `points_mm`、`bound_mm`（有证书的下界；两者一致时 `tight` 为真）以及 `reasons`；
- `minimum_wall` 与 `minimum_air_gap`：起限制作用的元件与元件对，没有问题时也给出（标准输出中同样有）；
- `cemented`：按设计接触的玻璃，不算间隙；`without_body`：薄透镜；`not_measured`：没有参与任何间隙测量的其他光学件，
  如棱镜和光阑。

规格没有给出档案时不施加任何限值。适用的是针对 `min_thickness_mm`、`edge_thickness_mm` 与 `min_air_gap_mm` 的规则。
内置的 `public-screening` 只限制边缘厚度，其余可在自己的档案中设定。

## 针对制造偏差优化

省略 `robust` 或设为 `"robust": {"enabled": false}` 时，沿用标称优化流程。下面的例子在复制出的
`interop-optimization` 目录中运行，给 L2 加上局部坐标系下 ±0.1 mm 的均匀轴向偏差。三个样本仅用于演示，
不足以估计量产良率。

```python
import json
from pathlib import Path
from os_optics_kit import optimize

path = Path("studies/optimize-expander.json")
spec = json.loads(path.read_text(encoding="utf-8"))
spec["robust"] = {
    "metric": "mean_loss", "weight": 1.0, "shortlist": 2, "audit": 1,
    "tolerance": {
        "cohort": "development", "seed": 7, "samples": 3,
        "parameters": [{
            "name": "axial", "unit": "mm",
            "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
                     "frame": {"component": "L2"}, "translation_mm": [0, 0, "$value"]}],
            "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}
        }]
    }
}
result = optimize.run(spec, "opt-robust", spec_dir=path.parent, max_evaluations=8)
print(result["robust"]["decision"], result["robust"]["locked_project_sha256"])
```

鲁棒优化要求 `value_use: exact` 和正数 `robust.weight`。公差研究根据种子和参数分布或 `physical_groups`
生成一份 `development` 样本表。每次探测、迭代和复验都将同一组偏差叠加到该候选自身的标称值上。
零偏差必须保持该候选不变。对跟随设计变量的 `set_*` 参数，应省略 `nominal`。物理误差参考系改变的候选不能入选。
固定标称光源、目标和环境。如需模拟光源误差，可在公差参数里声明。仅 `verify` 可以调整计算预算。

总目标等于标称目标加 `weight × metric`。TRF 将新增项的平方根作为单独一行残差，排在约束罚项之前。标称可行性仍需满足。
可选择下列指标之一。

| 指标 | 开发集上的值 |
| --- | --- |
| `mean_loss`、`worst_loss` | 各样本残差平方和的均值或最大值，包括按尺度归一化的约束违反量 |
| `failure_rate` | 不符合优化器可行性规则的样本占比 |
| `optical_failure_rate`、`joint_failure_rate` | 锁焦补偿后，公差研究中光学或联合判据未通过的样本占比。需提供 `tolerance.compensation.conditions`，联合判据还需逐件验收策略 |

[锁焦](locked-focus.md)需要一个以 mm 为单位的相对补偿器。联合指标可以继承优化器的[逐件验收策略](constraint-policy.md)，
也可以在 `robust.tolerance.compensation.constraint_policy` 中声明。两处同时声明时必须一致。
诊断读数保留在报告里，不触发回退。

失效率在局部可能保持不变，有限差分此时得不到有效梯度。只要有样本未解，候选就不能入选。
采用 `ray_loss: infeasible` 时，不以丢光后的读数计算可比损失。绑定单个 Project 的装配参数应在锁方后单独做公差研究。
求解器预算按候选计数，每次完整评估还要计算指定数量的样本及调焦试算。使用滞后行时仍会完整计算开发集目标。

历史文件记录搜索阶段的分数。选优前，优化器重算起点、排名靠前的 `shortlist` 个其他可行候选（默认 1）
和至多 `audit` 个落选点（默认 1，设为 0 关闭抽查），优先抽查最接近可行的落选点。新会话对各候选应用相同的
`verify` 设置，仅允许改变 `set_compute_budget` 和 `imaging.launch_grid`。直接复验中表现最好的可行候选
还需在另一个新会话中复现。复现不一致时继续检查其他候选，包括起点。

此时 `start`、`best`、`closest` 和可行性计数均以直接复验为准。`best-project.json` 使用直接复验的计算预算。
`result.json` 的 `robust` 保存成像请求、样本身份、两个阶段的分数、可行性翻转和失败记录。
锁方摘要为 `robust.locked_project_sha256`。独立验收前，先按[配对公差比较](paired-tolerance.md)的流程固定两份设计，
声明全部开发集种子，再进行独立公差研究。优化器不读取留出集。[误差组干预](sensitivity-interventions.md)使用开发集研究。

## 验证

扩束器（无需目录，os-optics 0.14.0）。案例脚本独立的 ABCD 最优解为 200.0572873 mm。

| 规格 | 方法 | 状态 | 计算次数 | 间距（mm） | 与 ABCD 之差 |
| --- | --- | --- | --- | --- | --- |
| `optimize-expander.json` | `trf` | `CONVERGED` | 42 | 200.0572870 | 3e-7 mm |
| `optimize-expander.json` | `slsqp` | `CONVERGED` | 9 | 200.0572869 | 3e-7 mm |
| `optimize-expander-infeasible.json` | `trf` | `NO_FEASIBLE` | 42 | closest：200.0572870 | closest 的裕量 −1.128 |

非球面镜头（[aspheric-lens](../../cases/aspheric-lens)，`studies/optimize-aspheric.json`）：五个变量（L1 前表面
半径、L5 后表面半径、L5 前表面四阶系数、L2 前表面二次曲面系数、像面位置）各在局部范围内，九个光斑 RMS 目标作为
目标量（对应案例的 1.6 mm 光束，约 f/15.6），近轴 EFL 保持在 50 ± 0.25 mm，玻璃厚度至少 3 mm，并用 `rays` 约束限制渐晕（轴上与 12.5° 的光瞳光线全部
到达，25° 至少 75 %）。两种方法使用相同的起点、边界、要求与预算（150 次计算）；os-optics 0.14.0，耗时在共享
机器上测得。

| 方法 | 状态 | 计算次数（起点 / 步 / 探测） | 可行 | 目标函数（起点 162.0） | 25° F 光斑（起点 86.2 µm） | 耗时 |
| --- | --- | --- | --- | --- | --- | --- |
| `trf` | `STOPPED`（预算） | 150（1 / 20 / 129） | 55 | 94.09 | 66.4 µm | 280 s |
| `slsqp` | `STOPPED`（预算） | 150（1 / 29 / 120），缓存命中 218 次 | 11 | 161.92 | 86.2 µm | 213 s |

`trf` 的最佳设计 EFL 为 50.137 mm，满足所有限值；用加倍的光瞳环再评估仍可行（目标函数 93.80，25° C 的到达比例
0.750，正好在下限）。SLSQP 把 `rays` 限值线性化为零导数，一步就深入渐晕区并在那里循环：它的最佳设计是起点旁的一个
有限差分探测点。不加 `rays` 约束时，`trf` 的目标函数降到 26.0，但 25° 视场的 96 条光瞳光线只到达 44、27 和 19 条：
光斑是靠渐晕变小的，这正是这些约束要防止的。

## 在 Python 中复用

```python
from os_optics_kit import optimize

result = optimize.run("studies/optimize-expander.json", "opt", method="slsqp")
print(result["status"], result["best"]["candidate"], result["counts"]["evaluations"])
```

`optimize.run(spec, out_dir, *, session=None, session_factory=None, adapter_options=None, workers=None)` 写出目录
并返回 `result.json`；`optimize.load_spec` 只校验规格而不计算。`os_optics_kit.study.solvers` 包含求解器：
`solve(adapter, Settings(...), recorder, executor=None)` 驱动任意评估适配器 `Adapter`，返回每次计算及停止原因；
`best` 与 `closest` 从中挑选。`os_optics_kit.study.probe_pool.ProbePool` 是 `--workers` 的执行器。

相关：[评估适配器](evaluation-adapter.md)、[研究](studies.md)、用 `os-optics-kit sensitivity` 给变量排序并检查最优解。
