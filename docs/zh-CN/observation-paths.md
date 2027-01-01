# 哪些光路到达了接收面？

[os-optics-kit](../../README.zh-CN.md) · [English](../en/observation-paths.md) · 简体中文

先按问题选一个接收面，明确采用哪次穿越。以下 Python 工具只读取内存中传入的记录，不会重新追迹。
要确认物理事件顺序，需要引擎记录采样历史。只保存了交点的旧结果仍可提供功率、发射身份和位置。
显示用的少量射线无法补全缺失的交互。

## 只计算需要的量

下面的合成例子中，两条不同光路均反射两次。理想正交镜每反射一次会翻转对应的局部方向分量。
在同一组镜面上反射两次，该分量保持原方向。

```python
from os_optics_kit.observation.paths import crossing_stats, path_metrics, select

x = {"surface_id": "strip/1", "kind": "reflection", "groups": ["X"]}
y = {"surface_id": "strip/2", "kind": "reflection", "groups": ["Y"]}
rows = [
    dict(observation_id="screen", source_id="lamp", spectral_index=0, sample_index=i,
         path_id=f"lamp#0.{i}", counted=True, power_W=p, events=hits)
    for i, (p, hits) in enumerate([(0.5, [x, y]), (0.25, [x, x]), (0.125, [])])
]
summary = path_metrics(rows, {"group_by": ["orders"], "representatives": 1})
assert summary["total"]["samples"] == 3
assert summary["classes"]["one_each"]["power_W"] == 0.5
assert summary["classes"]["even"]["power_W"] == 0.25
assert summary["coverage"]["partition_residual_W"] == 0

picked = select(rows, {"sequence": [{"group": "X"}, {"group": "Y"}]})
assert crossing_stats(picked)["power_W"] == 0.5
assert picked[0]["class"] == "one_each"
```

使用引擎的 `SampleHistory` 并选择 `crossings` 或 `events` 时，从
`evaluation.sample_history["crossings"]` 取交点。查看顶层的 `truncated`、`trace_budget_reached`、
`coverage` 和 `sinks`，了解未保留的射线、功率未知的交点和未继续追踪的贡献。
对同一个监视面，`crossing_index == 0` 表示首次，`is_last` 表示分支树中的末次。按此约定选取后，
再应用接纳窗口。分岔前的共有交点仅出现一次，两个子支可以各有一个末次交点。计算接收面读数时还要选中
`counted` 为真的记录。累加光线多次穿越透射监视面的功率会重复计算通过的光。各监视面应分别统计。

## 可单独使用的操作

- `crossing_stats(rows)` 汇总已有的 `power_W`，其中已含光谱及分支权重。`crossings` 是传入的交点数，
  `samples` 按光源和发射样本编号去重，`branches` 另计谱线索引与路径 ID。缺少身份时相应计数为
  `null`。把多个接收面放在一起相加或重复传入同一原生交点会报错。每个光束散射源拥有各自的发射序列。
  应保留散射面、父光束、谱线索引和原生行组序号。
- `classify(row, options)` 根据穿越前的物理事件给一条记录分类。诊断面穿越不增加反射计数。
  `axes` 按顺序声明两个互斥的镜组，默认为 `["X","Y"]`。`surface_groups` 将组名映射到精确的面 ID
  列表，替换指定组的归属，同时保留其他标签。可将某个单元拥有的面 ID 单独设为一组。
- `select(rows, options)` 返回匹配记录的副本，附上 `class` 和两组反射次数 `orders`。仅应用指定的条件。
  返回的交点还可以用于视点统计、图卡渲染或继续筛选。
- `path_metrics(rows, options)` 将传入的全部交点计入 `total`，并在 `classes` 中各归入一类。
  每个观测到的类别分别给出计数、功率（W）和相对于传入总功率的 `share`。分母为零时占比无定义。
  未观测到的类别省略。可选的 `group_by` 会对同一批交点再次分组，两套结果不能相加。
  同一分支或样本可能出现在多个组里。

所有选项字典均可省略。`classify`、`select`、`path_metrics` 共用 `axes`、`surface_groups` 和可选的
`board`。在原始记录上复算时，请传入相同设置。

## 反射阶次的含义

| 类别 | 穿越时已知的证据 |
| --- | --- |
| `one_each` | 两个指定镜组各反射一次 |
| `other_odd` | 两组次数均为奇数，至少一组超过一次 |
| `x_only`、`y_only` | 仅第一组或第二组的次数为奇数 |
| `even` | 两组均为偶数，至少一组非零 |
| `zero` | 已知没有反射，尚无证据判定为绕行。可能有透射事件 |
| `bypass` | 无中间交互的线段跨过板厚，且与板的闭合包围盒不相交 |
| `other` | 至少一次反射只带有指定两组以外的标签 |
| `unknown` | 历史缺失或不全、反射归属不明或冲突，或存在无法判定的交互 |

明确的空事件列表表示此前没有物理交互。缺失列表时无法得出这一结论。理想平面镜两组法向正交时，
反射次数 `Nx`、`Ny` 分别让对应的局部方向分量乘以 `(-1)^Nx`、`(-1)^Ny`。
判定主像还要结合位置与观察条件。对于折返、折射或曲面系统，应检查真实面序列、方向和位置。
若光路还在第三组镜面反射过，归入 `other` 后仍可用 `orders` 查询前两组各自的反射次数。

板的坐标以设计空间毫米为单位，需给出相互垂直的单位轴、全宽高和沿法向的厚度范围。只有无交互且两端
已知并位于板两侧的线段才可证明绕行。例中斜线段会碰到有限厚度包围盒的前端，但与中间的薄片不相交。

```python
from os_optics_kit.observation.paths import classify

board = dict(center_mm=[0, 0, 0], u=[1, 0, 0], v=[0, 1, 0], normal=[0, 0, 1],
             size_mm=[2, 2], z_range_mm=[-1, 1])
ray = dict(origin_mm=[0, 0, -2], point_mm=[3, 0, 2], events=[])
assert classify(ray, {"board": board}) == "zero"
assert classify(ray, {"board": dict(board, z_range_mm=[0, 0])}) == "bypass"
```

## 筛选、分组和查看样例

各条件取交集，同一条件列出的多个备选值满足任一即可。

| `select` 选项 | 选择条件 |
| --- | --- |
| `observation_ids`、`source_ids`、`path_ids`、`terminations` | 名称精确匹配列表 |
| `sample_indices`、`spectral_indices`、`crossing_indices` | 非负索引列表 |
| `counted`、`on_area`、`accepted` | 布尔标志 |
| `wavelength_nm`、`region_mm` | 闭区间 `[min,max]` 及接收面局部坐标 `[umin,vmin,umax,vmax]` |
| `projected_region` | 平行截面上的矩形窗口或有限矩形孔阵列，见下例 |
| `classes`、`orders` | 类别列表或两组精确的反射次数 |
| `entry_surface_ids` | 首次物理交互的面在列表中 |
| `surface_ids`、`owner_ids`、`groups` | 任意一次交互匹配。各条件允许匹配不同次交互 |
| `sequence` | 物理交互顺序及数量精确匹配。每步可以是面 ID 或包含 `surface_id`、`owner_id`、`group`、`kind`、`event` 任意组合的对象。空列表要求没有交互 |

如果缺失的证据可能改变筛选结果，该次调用抛出 `MissingEvidence`（属于 `ValueError`）。在 `classes` 中加入 `unknown` 可保留
未分类记录，也可指定 `missing="exclude"` 只留下证据明确的匹配记录。筛选前应查看
`coverage.unknown_power_W` 和 `coverage.unchecked_bypass_crossings`。
要区分证据不足时排除的交点与测得的零，针对单个接收面用关键字参数 `coverage` 给 `select` 传入空字典。
同一次筛选会写入未决交点数 `unresolved_crossings` 和对应功率 `unresolved_power_W`。若这些交点中
有任何一条缺失功率，该总量为 `null`。已被其他条件明确排除的交点不计入未决项。

`path_metrics` 允许用 `group_by` 指定分组维度列表。可选项包括 `class`、`orders`、`sequence`
（面 ID 与交互种类的有序对）、`groups`、`entry_surface_id`、`kinds`、`surface_ids`、`owner_ids`、
`events`（事件名称）、`source_id`、`sample_index`、`spectral_index`、`wavelength_nm`、`path_id`、
`crossing_index`、`line_index`、`scatter_surface_id`、`parent_path_id`、`termination`、`termination_surface_id`、
`counted`、`on_area`、`accepted`。
结果中的 `groups` 列出各组及其键值。`representatives` 限制每类保留的样例数，先选功率较高的记录，
功率相同时按发射和交点身份确定顺序。样例选择不影响统计。

运行量随交点及所记录的物理事件数增加。身份去重和序列分组需要额外内存。不关心反射次序时可单独使用
`crossing_stats`。十条谱线共享 32 个发射位置时，320 条记录仍只有 32 个不同的发射样本。
`effective_samples` 为按发射身份合并后各功率占比的平方和的倒数，衡量权重集中程度。
总功率为零时该量无定义。收敛性需另作采样研究，特别是罕见路径。

## 不重新追迹，检查邻近孔口

只有在确认区间内介质均匀、无遮挡、无中间交互时，才适合使用以下局部近似。位移沿接收面法向取正负号。
对局部方向 `(du,dv,dn)`，投影坐标为 `(u,v) + offset_mm * (du,dv) / dn`。可用 `projected_uv` 直接取坐标。
筛选条件 `projected_region` 仅使用投影坐标判断是否入选，仍保留接收面上的原始位置和功率。
它无法仿真更换光阑后新放入、改变方向或散射的光。

```python
from os_optics_kit.observation.paths import projected_uv, select

row = dict(observation_id="gate", u_mm=0.99, v_mm=0.25, direction_u=0.6,
           direction_v=0, direction_n=0.8, absorbing=False)
mask = dict(offset_mm=0.05, region_mm=[-1, -1, 1, 1])
assert abs(projected_uv(row, mask["offset_mm"])[0] - 1.0275) < 1e-12
assert not select([row], {"projected_region": mask})
holes = dict(pitch_mm=[2, 3], opening_mm=[0.8, 1], counts=[4, 3], center_mm=[0, 0])
assert select([row], {"projected_region": {"offset_mm": 0.05, "apertures": holes}})[0]["u_mm"] == 0.99
```

可选 `region_mm`、`apertures` 或两者的交集。默认位移为零。有限阵列的孔数为 `counts`，节距为
`pitch_mm`，各孔的全宽高为 `opening_mm`。每项可用单个数或两个方向的数值对。
可选的 `center_mm` 指整个阵列的中心，包括孔数为偶数时，默认为原点。`azimuth_deg` 可绕该中心
把孔与点阵一起由 +u 向 +v 旋转指定角度。

一次只选一个接收面。非零位移要求方向已知且 `abs(dn) > 1e-12`。沿光线方向外推时，需要有依据确认
该交点允许光线穿过。优先采用记录对应的 `absorbing`、`absorbing_extent`、`on_area` 信息。
可选的 `absorbing` 参数仅在缺少接收面信息时使用，不能覆盖已知的吸收行为。反向外推不能越过
位置已知的上一次物理交互或发射点。缺少必要信息或光路已被阻挡时，该项筛选报错，也可显式指定
`missing="exclude"` 排除这些记录。

## 连接两个面上的观测记录

给 `join_paths` 传入来自**同一次追迹**的两个列表，每个列表只含一个面。如果同一分支能反复穿越
某个监视面，请先明确选取首次或末次。返回值给出两面的 ID、配对记录在原列表中的索引及逐条未匹配原因。
配对按左侧的输入顺序排列。可在任一侧单独进行测量。

```python
from os_optics_kit.observation.paths import join_paths

launch = dict(source_id="lamp", spectral_index=0, sample_index=7, path_id="lamp#0.7")
image = [dict(launch, observation_id="image")]
gate = [dict(launch, observation_id="gate")]
report = join_paths(image, gate)
assert report["matches"] == [{"left": 0, "right": 0, "basis": "path_id"}]
assert not report["unmatched_left"] and not report["unmatched_right"]
```

默认连接要求发射源、样本索引、谱线索引和分支 ID 相同。不同分支保持独立，包括父支和子支。
没有唯一对应关系的穿越会保留为未匹配。旧记录若缺少分支 ID，需要其他证据证明该发射样本在该谱线上
只可能有一个分支。此时可显式指定 `assume_unbranched=True`。这种连接仍要求两边的记录均唯一，
并会标注 `basis="assumed_unbranched"`。仅看到一行记录不足以证实不分支假设。连接本身不能推断
缺失的物理交互、方向翻转或到达顺序。

### 沿分光前的路径回查

若要判断某次穿越前经过了哪里，通过 `history=` 传入引擎采样历史或其**未筛选**的 `crossings` 列表。
以 `crossings` 或 `events` 级别记录至少两个面，确认历史中包含要查询的两个监视面。
左侧传入下游交点，右侧传入有资格作为前驱的交点。是否要求落在有效区（`on_area`）、
计入读数（`counted`）或位于某窗口，由调用方显式选择。

```python
from os_optics_kit.observation.paths import join_paths

source = dict(source_id="lamp", spectral_index=0, sample_index=7, row_index=0)
gate = dict(source, observation_id="gate", path_id="parent", parent_path_id=None, counted=True,
            preceding_observation_id=None, preceding_row_index=None)
monitor = dict(source, observation_id="watch", path_id="parent", parent_path_id=None, counted=False,
               preceding_observation_id="gate", preceding_row_index=0)
image = dict(source, observation_id="image", path_id="child", parent_path_id="parent", counted=True,
             preceding_observation_id="watch", preceding_row_index=0)
history = {"crossings": [gate, monitor, image]}
accepted = [r for r in history["crossings"] if r["observation_id"] == "gate" and r["counted"]]
result = join_paths([image], accepted, history=history)
assert result["matches"] == [{"left": 0, "right": 0, "basis": "preceding", "hops": 2}]
```

每条左侧交点按同源、同谱线、同发射样本的 `preceding_observation_id` 与 `preceding_row_index`
回查至最近的已选右侧祖先。完整表中需要保留未计入读数的交点和中间穿越。`hops` 是沿途经过的
前驱链接数，包含重复穿越。同一父支可对应多个子支。合计上游功率时请先对右侧索引去重。

前驱链完整但未找到已选祖先时，未配对记录标为 `status="unmatched"`。证据不足时标为
`status="unresolved"`，例如行记录缺失、身份冲突、再入顺序有矛盾或存在循环引用。
缺失的前驱不会自动用无分支假设补全。这两种状态均无法证明射线绕过了实体孔口。
索引占用随所给交点数增加，每次回查沿该交点的已记录历史进行。
