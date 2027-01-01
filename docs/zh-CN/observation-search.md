# 比较和优化观察指标

[os-optics-kit](../../README.zh-CN.md) · [English](../en/observation-search.md) · 简体中文

## 比较已有测量

评价指标应当对应实际用途。只看中心和兼顾五个离散视点，选出的方案可能不同。下面的示例省略了仪器和采样信息，因此工况显示为 `unverified`。

```python
from os_optics_kit.observation.search import compare

rows = [
    {"id": "base", "role": "baseline", "report": {"W": [5, 3, 3, 4, 4]}},
    {"id": "wide", "report": {"W": [4, 4, 4, 4, 4]}},
    {"id": "gap", "report": {"W": [4, 5, None, 5, 5]}},
]
center = {"path": "W.0", "unit": "W", "goal": "max"}
weakest = {"path": "W.*", "reduce": "min", "count": 5, "unit": "W", "goal": "max"}
first = compare(rows, {"center": center})
second = compare(rows, {"weakest": weakest})
assert (first["best"], second["best"]) == ("base", "wide")
assert second["rows"][2]["comparison"] == "insufficient"
```

`compare(rows, metrics, conditions=...)` 只读取传入的数据。命令 `observe search` 也可以接收包含 `rows`、`metrics` 和可选 `conditions` 的 JSON 对象。每行需提供唯一字符串 `id` 和一份 `report`，可给其中一行设置 `role` 为 `baseline`。对任何搜索结果的 `rows` 都可以重新排名，无需追迹。

每个指标用 `path` 指向报告中的数值，用 `unit` 声明与报告相同的单位，例如 `mm`、`W` 或表示比例的 `1`。若原始量的显式单位与声明冲突，该量不可用。键名本身含点时可用数组列出各层键名。列表下标从零开始。例如，可将 `checks.spot.result.fields.*.target_r80_mm` 的 `reduce` 设为 `max`，取得各视场相对目标点的最大能量分位半径。可用 `count` 要求指定数量的观测值。任意一项缺失或非有限数，该指标即不可用。汇总方法有 `min`、`max`、`mean`、`sum` 和 `rms`。

| 选择 | 作用 |
| --- | --- |
| 省略 `goal`、`min` 和 `max` | 仅作为比较列展示。该列缺值不影响排序。 |
| `min` 或 `max` | 设置含端点的上下界。未设门槛时，`within_limits` 为未知。 |
| `goal` | 选择 `min`、`max` 或指定数值目标，数值目标按绝对偏差最小排序。未设置目标时 `best` 为空。 |
| `priority` | 按整数优先级从小到大逐项比较，优先级默认 0。同级按指标名排列，全同分保留输入顺序。 |
| `when` | 要求所列报告路径对应指定值。如果报告含截断标志，可使用 `{"checks.spot.coverage.truncated": false}` 等条件。 |
| `allow_partial` | 显式允许使用适用性为部分覆盖的测量。可在 `limited` 中查看这些量。 |

一份部分完成的报告里，可用的检验仍能独立参与比较。目标或约束缺值、所需检验失败、报告已过时、所选物理量超出适用范围或工况不一致时，相关方案不参与排名。仍保留逐项报告、数值、原因、违反的约束及相对基线的差值。默认比较整个 `conditions` 对象。有意切换视点时，可以传入 `["frame", "sources", "sampling"]` 等列表，仅固定列出的量。缺少明确要求的工况时不能入选。设置为 `false` 可关闭工况比较。未记入工况的数据仍需核对其假设。

## 探索参数

编辑生成的 JSON，选择检验、参考面、采样和优化指标。示例以所选路径接收功率为目标，另列总接收功率和光斑指标。判别主像还需结合期望的空间范围和观察窗口。

```bash
python -m os_optics_kit observe example search --out sweep.json
python -m os_optics_kit observe search sweep.json --directory measurements --out results.json
python -m os_optics_kit observe search sweep.json --directory measurements --resume --out resumed.json
```

Python 接口接收同一份计划。选出的候选可以还原为独立的测量请求。

```python
from os_optics_kit.observation import example
from os_optics_kit.observation.search import candidate_request, search

plan = example("search")
plan["budget"] = {"max_evaluations": 2, "max_traces": 2}
result = search(plan)
for row in result["rows"]:
    print(row["id"], row["state"], row["values"])
    if row["id"] == result["best"]:
        request_to_repeat = candidate_request(result["plan"], row)
```

在 `variables` 中用 `path` 指向 `request` 中已有的字段，也可以用 `paths` 绑定多个字段。数值沿用原字段的单位，可选填 `unit` 在结果中标注。未提及的字段保持固定。默认加入原始请求作为基线。设置 `baseline` 为 `false` 可省略这一项额外比较。局部求解器仍会计算起点。

| `method` | 参数 |
| --- | --- |
| `grid`（默认） | 按变量名排列后取笛卡尔积。每项可以给出显式 `values`（含离散选项）、相对原字段的数值 `offsets`，或在 `bounds` 内取等距的 `count` 个点，单点时取中点。 |
| `paired` | 对等长列表中相同序号的值配对。 |
| `sensitivity` | 每次改变一个变量。数值探针的 `slope_per_unit` 为相对基线的指标差除以变量差。 |
| `tolerance` | 指定 `draws` 次数和可选的 `seed`（默认 0）。`tolerance` 表示对称均匀分布半宽，`sigma` 表示高斯分布标准差。变量间独立抽样，同一变量绑定的所有字段使用相同偏差。统计分列门槛结果、未判定项和参数越界项。 |
| `local` | 为每个连续变量设定 `bounds`。Kit 的有界 SLSQP 求解器在约束下优化第一项目标，其余目标用于同分排序。变量 `scale` 默认为上下界之差，指标的 `scale` 用于求解中的数值缩放。标量目标采用单调的反双曲正弦变换。 |

上下界含端点。越界候选原样记录，跳过追迹。局部搜索要求上下界不同，绑定在一起的参数有共同的界内初值，并至少设置一个目标或约束。可选 `solver` 对象接受 `max_evaluations`（求解器默认最多评估 200 次）、`max_iterations`、`ftol`、`diff_step` 和 `difference`（`central` 或 `forward`）。孔口遮挡突变时可用显式档位对比，并检验采样敏感性。`best` 的范围限于已评价的可行候选。求解器的终止原因另列。

## 控制工作量

搜索命令退出码为 0 表示已返回报告。使用排名前请检查 `execution` 和 `stop_reason`。
达到预算或部分评价未完成时，计划内的候选仍可能缺少测量。

计划中的可选 `budget` 可以限制新增评价次数（`max_evaluations`）、追迹次数（`max_traces`）、独立发射样本数（`max_samples`）、经过的秒数（`time_limit_s`）以及证据与续跑记录写入字节数（`max_storage_bytes`，不含临时所有权信息和调用者保存的输出 JSON）。单个请求还可设置自己的 `budget`，包括每次评价的 `max_memory_mib` 和存储历史的 `max_crossings`。两者都有限额时取可用余量中较紧的一项。调度器在派发前预留共享配额，按实测用量返还余额。未知消耗保留预留量。限额紧时同时执行的数量可能降低。

通过 `--workers N` 或 `workers=N` 使用[研究任务调度器](studies.md)。启动进程的 Python 脚本应使用 `if __name__ == "__main__":` 包裹入口。按 Ctrl-C 或通过 Python 的 `cancel` 传入取消事件可以停止派发。已启动的评价在检查点停止。查看 `stop_reason`、`planned`、`unlisted`、逐项状态及 `cost` 可了解已进行和未进行的工作。局部搜索的候选数在求解过程中确定。

串行搜索默认在内存保留最近一份兼容的射线数据，多个观察窗口可以复用一次追迹。设 `memory_cache` 为 `false` 可关闭隐式缓存。要在 Python 中限制容量，可从 `os_optics_kit.observation` 导入 `ObservationCache` 并传入 `cache_dir=ObservationCache(max_bytes=...)`。显式指定的缓存目录优先。多进程时可通过目录共享数据。`cost` 中的 `evidence_hits` 表示利用缓存射线做的新测量次数，`peak_cache_bytes` 为保留的最大单份数据字节数，`reused` 为无需重新测量的整份报告复用次数。

下例只改变固定接收面上的正方形统计窗口，固定参考系、光源和采样。功率只作为比较列显示，不设目标或通过门槛。

```python
from os_optics_kit.observation import example
from os_optics_kit.observation.search import search

request = example("layers")
request["checks"] = [{"kind": "flux", "select": {"region_mm": [-4, -4, 4, 4]}}]
result = search({
    "request": request,
    "variables": {"window": {"path": "checks.0.select.region_mm",
                             "values": [[-2, -2, 2, 2], [-1, -1, 1, 1]], "unit": "mm"}},
    "conditions": ["frame", "sources", "sampling"],
    "metrics": {"power": {"path": "checks.flux.result.power_W", "unit": "W"}},
    "budget": {"max_traces": 1, "max_storage_bytes": 0},
})
print(result["cost"], [r["values"]["power"] for r in result["rows"]])
```

可选的 `--directory` 会原子写入计划和每项报告。配合 `--resume`，相同请求和实现可以复用已完成的报告。未完成的测量单独保留。引用外部工程文件、运行目录等可变依赖时会重新读取。`--cache-dir` 可独立选择观测证据缓存。这两项都不会要求完整导出引擎结果。仅修改排序标准时无需重新测量。要完全离线比较，可将已保存的记录传给 `compare`。
