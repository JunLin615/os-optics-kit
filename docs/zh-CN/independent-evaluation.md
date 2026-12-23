# 对定稿设计做独立评估

[os-optics-kit](../../README.zh-CN.md) · [English](../en/independent-evaluation.md) · 简体中文

比较几种搜索方法时，需要一个对方法一无所知的评判者。`os_optics_kit.independent_evaluation` 读取以匿名键命名的原生 Project，在评估者掌握的条件下逐一测量。这些条件包括评价配置、材料库版本、制造误差批次和调焦行程。相同的工作只做一次。中断后再次运行，会从停下的地方继续。每个键的结果写明测了什么、哪些不合格、哪些仍未知。

这是供比较的主持者在搜索结束后离线使用的工具。它不给设计排名，也不向设计会话返回任何内容。研发期间比较自己的两套设计，请用[配对公差比较](paired-tolerance.md)。

## 准备输入

每个设计一个文件夹，以键命名，只放原生 Project 和可选的声明文件：

```text
prescriptions/<key>/project.json
prescriptions/<key>/notice-<sha256>
```

出现其他文件时，导入以 `INPUT_NOT_CLEARED` 停止。Project 的字段名或任何文字中含有 `arm`、`run`、`team`、`score` 等研究用词时也会停止，并指出所在字段。全部 Project 都检查通过后，读取器才会读到其中任何一个，文件也才会被复制。键与方法、运行或提交的对应表请放在该文件夹之外，评估者用不到它。

请在导出处准备每个 Project：

```bash
python -m os_optics_kit.independent_evaluation clear project.json --key p01 --out prescriptions
```

`clear` 把描述文字以及零件、模型和状态的名称改成中性文字，并去掉搜索目标。引擎必须把副本识别为同一项计算。元件 id 和材料的来源说明保持原样，其中的名称若被拒绝，请自行修改。这项检查只识别用词，不能判断含义，因此发布前仍要通读文字和声明文件。

清单写明测量内容。这份[示例](../examples/independent-evaluation/manifest.json)是完整的：

| 字段 | 内容 |
| --- | --- |
| `software` | 引擎版本与构建、Kit 版本与源码摘要。下面的 `software` 命令会打印本机的值。演练时可以为 null |
| `producer` | `kind`（`engine` 或 `synthetic`）、`name`、`revision`、`wheel_sha256`。读取器必须是同一个来源 |
| `keys` | 键就是设计物理数据的摘要时用 `PHYSICAL`，否则用 `OPAQUE` |
| `conditions` | 按名称列出：`task`、`profile`、`materials`、`batch`（`namespace`、`count`、`table`）、`compensation`（`half_stroke_um`、`steps_per_side`）、`min_passes` |
| `queue` | 每行一个 `key` 和 `condition`。重复的行只测一次 |

未知字段会被拒绝。任何层级的字段名、条件名和键，只要含有 `arm`、`run`、`team`、`membership`、`rank`、`score` 等研究用词，也会被拒绝。Project 中与种子有关的字段同样会被拒绝，只有光源、相位屏或粗糙表面用来抽取光线的数值 `seed` 除外。名称会按原样公布，条件中字段的值不做搜索，因此请选用中性名称。批次的命名空间为 `development`、`validation` 或 `sealed`。同一任务中，一张误差表不能用于两个命名空间。

## 运行

```bash
python -m os_optics_kit.independent_evaluation software
python -m os_optics_kit.independent_evaluation create manifest.json --inputs prescriptions --out evaluation
python -m os_optics_kit.independent_evaluation run evaluation --max-steps 50
python -m os_optics_kit.independent_evaluation run evaluation
python -m os_optics_kit.independent_evaluation status evaluation
python -m os_optics_kit.independent_evaluation export evaluation --out results
python -m os_optics_kit.independent_evaluation compare evaluation LEFT RIGHT
```

`create` 只做检查，不测量。`run` 先测名义设计，再逐件测量批次，每一步写一条记录。`run` 必须使用与 `create` 相同的 `--reader` 和 `--measure`，否则以 `READER_MISMATCH` 拒绝。退出码 2 表示还有步骤未完成（或比较未决），1 表示两个条件有差异，4 表示命令被拒绝。

- **共用测量。** 一次评估的身份由软件、来源、读取器、除 `min_passes` 以外的全部条件和设计共同决定。同一设计提交两次，共用一次评估。换了材料库版本、批次或调焦网格则分开测量，同一镜头声明了不同的适用波段时也分开测量。`evaluation` 相同的文件共用同一次测量。
- **同一设计。** 默认读取器比较物理数据的摘要，因此零件、模型和状态的名称不影响共用。玻璃的名称则有影响，因为材料库按名称查找。玻璃的名称或数据与材料库不符的镜头记为 `UNKNOWN`，原因是 `PRESCRIPTION_REFUSED`，它不会代表玻璃名称正确的同一镜头。元件中含有目录产品时，只有引擎项目哈希相同的 Project 才共用，改过名称的副本会再测一次。`identity.method` 写明采用的方式。
- **重新开始。** 再次运行同一条命令即可。已完成的步骤保留，被打断的步骤重新测量。连续三次被打断后记为未知。`--retry-errors` 重做以错误结束的步骤，次数上限相同。重做完成之前，原来的错误记录仍然有效。
- **材料。** `run` 继续处理某个设计之前，会让读取器重新识别它。材料库版本缺失，或不再是清单声明的那一份时，运行停止，不写任何记录。
- **提前结束。** 名义设计不合格，或读取器不支持该设计时，评估到此结束。各件记为未知，不记为不合格。
- **多个进程**可以处理同一个评估文件夹，每个进程只取其他进程没有占用的设计。
- **原始证据**留在评估文件夹中，结果引用其摘要。`--drop-evidence` 只保留摘要。记录被改动、证据被改动或缺失、记录编号出现空缺时，命令会拒绝。丢失某个设计最新的记录不会留下空缺：相应步骤会重新测量，原来的成本也随之丢失，因此请完整保存该文件夹。

除 `software` 外，这些命令拒绝在设计会话或审查会话中运行，也拒绝使用设计工作区内的文件夹。

### 用已安装的引擎测量

默认读取器配合[成像研究](imaging-study.md#用已安装的-engine-测量)的引擎测量函数，可以测量真实镜头。请从本地 wheel 安装引擎，把 `ENGINE_SHA` 设为它的完整 Git 版本，并在 `create` 和 `run` 中给出同一个函数：

```bash
os-optics-kit study imaging producer --revision "$ENGINE_SHA" --out producer.json
python -m os_optics_kit.independent_evaluation create manifest.json --inputs prescriptions --out evaluation \
  --measure os_optics_kit.study.imaging.acquire:measure
python -m os_optics_kit.independent_evaluation run evaluation --measure os_optics_kit.study.imaging.acquire:measure
```

- `prescriptions` 可以直接复制 `os-optics-kit node portfolio export --projects` 写出的同名文件夹。同时写出的 `ledger.json` 和 `membership.json` 留给分析者。它的键为 `PHYSICAL`。多次运行的导出中，同一个键下的 Project 可能不同，例如声明的波段不同。合并这类导出时，请给每个 Project 单独的 `OPAQUE` 键。
- 清单中的 `producer` 就是 `producer.json` 的内容。请求写明的引擎构建与本机不符时不会测量，记为 `EXECUTION_ERROR`。
- `profile` 是成像研究的一项任务，有批次时要写明 `sigma`。`materials` 写明材料库版本及其摘要。
- `batch.table` 是 `study imaging batch` 为该配置写出的表。采样不同的条件要各自按自己的配置生成误差表，并使用相同的命名空间、名称、种子和件数，这样各件才能配对。
- 配置中可以不写 `half_stroke_um`。写了就必须与 `compensation` 中的值相同。

## 阅读结果

`export` 写出 `<condition>/<key>.json`（[示例](../examples/independent-evaluation/result.json)，合成数据）和 `summary.json`。每份文件只包含自己的键、摘要、数值和原因代码，不含路径、Project 中的文字、读取器的消息或其他键。

| 读数状态 | 可能的判定 |
| --- | --- |
| `MEASURED` | `PASS`、`FAIL`，或另有要求未能判定时的 `UNKNOWN` |
| `PHYSICAL_VETO` | `FAIL`：该设计无法存在或无法工作，例如两个实体重叠 |
| `UNSUPPORTED`、`UNKNOWN`、`EXECUTION_ERROR` | 只能是 `UNKNOWN` |

配置没有为位置声明任何限值时，读数为 `MEASURED`，判定为 `UNKNOWN`，原因为 `NO_LIMIT_DECLARED`。数值、最佳 MTF 及其位置照常报告，但最佳位置不算已确定。此时只有物理否决仍能使设计或某一件不合格，已声明的目标仍可能未达到。

`numerical` 说明读数的可信程度。各级光瞳网格结果一致的调焦位置计为 `measured`。配置只有一级网格时也计为 `measured`，此时 `converged` 为 null。网格结果不一致的位置计为 `unknown`，从未尝试的位置计为 `unreached`。

`target` 是对名义设计更严格的要求。总长是处方本身的属性，因此只要超过配置中的 `target_max_ttl_mm`，即使像质无法测量，目标也判为 `FAIL`，读数本身仍为 `UNSUPPORTED` 或 `UNKNOWN`。仅仅缺少衍射计算，绝不会使目标不合格。默认读取器从成像研究取得总长。条件没有写明材料库版本时不使用该研究，总长未知。

每一件只有在写明自己的误差抽样（`sample`）和自己的受扰装配（`assembly`）时，才能判为合格或不合格。没有写明的物理否决，或借用另一件标识的物理否决，记为执行错误，该件仍为未知。

`robust.counts` 始终闭合：合格、不合格与未知之和等于计划件数。`pass_bounds` 是未知件所允许的最小和最大合格数。`min_passes` 为 128 件中的 52 件时，52 件合格加 1 件未知为 `PASS`，51 件合格加 1 件未知为 `UNKNOWN`，51 件合格且没有未知为 `FAIL`。`joint` 合并的是这同一个设计的名义目标和合格率。一个设计像质达标、另一个设计合格率达标，合起来不算交付。

对每一件，`original` 是装配后传感器原位的读数，`compensated` 是行程内最佳位置的读数，附有位移、最差视场与方向，以及位移是否落在行程端点。位置以行程上的步序识别。读取器返回的位移可以带有远小于一步的舍入误差：保存的是该步的精确长度，零位上的舍入误差仍表示原位。`coverage` 统计计划、到达和测量的传感器位置数。

`cost` 包括重复的尝试。`cpu_us` 和 `wall_us` 覆盖一个设计从一步到下一步的全部工作，含检查和写文件。`reader_cpu_us` 和 `reader_wall_us` 是其中读取器所用的部分。CPU 时间取自评估进程及其已结束的子进程。`bytes_written` 按实际写出的大小统计每份记录和证据文件。每次运行中每个设计最后一份记录的写入时间，以及队列文件和 Project 副本，都不计在内。`import` 是首次识别该 Project 的成本。随进程一起中止的步骤没有时间读数，此时 `complete` 为 false。被共用的评估在每份文件中都写出全部成本，在 `summary.json` 中只计一次。

## 检查采样

`compare` 对同一批设计的两个条件逐件配对。两个条件只能在采样上不同。误差表可以写有另一份配置的摘要，但其中的抽样必须相同。

| 不同之处 | 默认必须一致的内容 |
| --- | --- |
| `steps_per_side` | 判定没有改变，没有只在一侧存在可用位置的件，且 95% 的最佳 MTF 相差不超过 0.005 |
| `field_radii`、`azimuths_deg` | 每一件在每个共同的传感器位置上，共同方向的读数和全视场最差值都要一致：MTF 相差不超过 0.005，相对照度相差不超过 0.01 |
| `pupil_samples` | 每个方向都满足同样的限值，且两侧的光瞳密度确实不同 |

无论哪种情况，名义设计的判定、MTF 和相对照度都必须一致。两侧都没有可用位置时，在每个共同位置上不合格的原因必须相同。检查视场和光瞳时，任何读数都不得超限，任何一项要求在共同位置上都不得改变结论，MTF 也不例外：0.200 与 0.199 之差在容差之内，但限值为 0.2 时两者结论不同，即使该件在别的位置合格，也算有差异。两组视场采样必须有共同的方向。报告给出畸变的最大差值，以及最差视场移动的次数。几种采样同时不同时，各自的规则一并适用，但不再允许 5% 的例外。

存在未知读数、缺少数值或配置没有限值时，比较结果为 `UNRESOLVED`，除非已有读数足以排除一致。两个条件还有其他差别时也是如此，`not_comparable` 会列出这些差别。只在其中一个条件下排队的设计计入 `unpaired`，不参与判断。`--policy` 接受写有其他限值的 JSON 文件。

## 读取器

测量由读取器完成。它提供 `producer`、`configuration`、`identify(project, condition)`、`nominal(project, condition)` 和 `unit(project, condition, index)`。读数在 `grid` 中写出每个位置、每个方向的数值，也可以为 null。检查视场和光瞳时需要它。它只留在评估文件夹中。每个读数写入前都要检查。没有 MTF 或没有写明位置的合格、没有证据或仍有位置未判定的不合格、网格未收敛却计为已测量的位置、条件不允许的调焦位置，以及与 `grid`（没有 `grid` 时与原位读数）矛盾的判定或已确定的最佳位置，都记为执行错误。没有 `grid` 的物理否决表示每个位置都因所列原因不合格。原因随位置变化时，请给出 `grid`。`identify` 返回相同 `prescription` 的 Project 共用一次测量，因此凡是可能影响读数的差别，都必须体现在该值中。

默认读取器使用已安装的引擎和 Kit。它通过引擎加载每个 Project，把无效的光学实体报告为物理否决。同一传感器面上的多色衍射需要 Kit 的共面成像研究（`os_optics_kit.study.imaging`）、条件中的材料库版本，以及由 `--measure MODULE:NAME` 给出的测量函数。`os_optics_kit.study.imaging.acquire:measure` 使用已安装的引擎。缺少材料库版本时，有效设计的读数为 `UNSUPPORTED`，原因为 `DIFFRACTION_UNAVAILABLE`。缺少测量函数时，原因为 `MEASUREMENT_UNAVAILABLE`。[运行结果中的 MTF](mtf.md) 对每个波长分别归一化，会掩盖横向色差，因此不用它代替。

用 `--reader MODULE:NAME` 可以换成自己的读取器，即一个以清单中 `producer` 为参数的函数。评估会记录读取器和测量函数的名称、源文件摘要和设置。测量函数必须定义在模块顶层。对象必须在 `configuration` 属性中以 JSON 写明所有可能影响读数的设置，没有设置时写 `{}`，计数器和缓存不要写入。换了设置后继续运行会被拒绝。导入的模块不受追踪，`producer` 由评估者自行声明，因此较大的适配器请在其中写明版本。要用真实 Project 和虚构读数演练整个流程，请运行：

```bash
python docs/examples/independent-evaluation/rehearsal.py --out run-rehearsal --task wide
```

它导出的每份结果都带有 `"synthetic": true`，没有测量任何镜头。

## 在 Python 中使用

```python
from os_optics_kit import independent_evaluation as ie
from os_optics_kit.independent_evaluation.kit_reader import KitReader


def evaluate(manifest, inputs, folder, measure=None):
    reader = KitReader(manifest["producer"], measure=measure)
    ie.create(manifest, inputs, folder, reader)
    ie.run(folder, reader)
    return [ie.result(folder, row["key"], row["condition"]) for row in manifest["queue"]]
```
