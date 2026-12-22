# 物理分组公差与同件重放

[os-optics-kit](../../README.zh-CN.md) · [English](../en/physical-tolerances.md) · 简体中文

在[公差研究](studies.md)中，同一制造误差可以影响多个参数。例如，元件局部 X、Y 两个方向的偏心量
共用一个径向限值。保存无量纲抽样值和带符号的实际偏差后，可以让另一份设计经历相同的扰动。

## 试用 5 µm 径向限差

将下面的规格保存为 `plate.json`。示例使用内置偏振设计，在波片局部坐标系中平移。
限值单位为 µm，参数和施加的偏差单位为 mm。

```json
{
  "design": {"builder": "polarization_control"},
  "samples": 8, "seed": 17, "cohort": "development",
  "parameters": [
    {"name": "dx", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": ["$value", 0, 0]}]},
    {"name": "dy", "unit": "mm", "ops": [
      {"op": "transform", "selector": {"ids": ["HWP"]}, "frame": {"component": "HWP"},
       "translation_mm": [0, "$value", 0]}]}
  ],
  "physical_groups": [
    {"id": "plate-centering", "kind": "radial", "channels": {"x": ["dx"], "y": ["dy"]},
     "limit": {"value": 5, "unit": "um"}, "distribution": {"kind": "normal", "truncate_sigma": 3}}
  ]
}
```

```sh
os-optics-kit tolerance plate.json --out frozen --draw-only
os-optics-kit tolerance --verify-seed frozen
os-optics-kit tolerance plate.json --replay-samples frozen --plan-only --out replay
```

第一条命令在运行前保存样本。第二条检查归档，再按种子重新抽样并逐字节核对。第三条读取和校验冻结偏差，
全程不生成新的随机数。可以检查 `replay/requests/s0001.json`，或运行 `os-optics-kit study run replay`
执行计划。给重放命令加上 `--base alternate.json`，即可将同一批偏差施加到另一份兼容的标称 Project。

## 声明物理组

声明 `physical_groups` 后，参数上不再填写分布。每个参数名只能出现在一个组的一个通道中，且必须全部覆盖。
每个通道都是非空的参数名列表，同组参数单位须相同。非负限值 `limit` 可直接用参数单位填写，也可显式给出
数值和单位。每组都要声明 `distribution`，可选 `{"kind":"uniform"}` 或
`{"kind":"normal","truncate_sigma":3}`。图纸或工艺能力给出的限值无法单独确定概率分布。
正态分布下，限值等于正的截断倍数乘以标准差 σ。

| 类型 | 通道 | 限值含义 |
| --- | --- | --- |
| `shared` | `{"value":["nd_A","nd_B"]}` | 一个带符号偏差的绝对值上限。同批材料的同一物性放在同一通道，不同物性分组。单参数组可表示独立标量。 |
| `radial` | `{"x":["dx"],"y":["dy"]}` | 二维合成模长上限。均匀分布按圆盘面积均匀抽取，正态分布按半径截断各向同性二维正态分布。 |
| `surface_pv` | `{"quartic":["q"],"astig_0":["a"],"astig_45":["b"]}` | 同一面的三个残余面形模式共用一个峰谷值（PV）上限。 |

面形模型中，t 为归一化瞳半径的平方，θ 为方位角。残余高度为
`4 q t(t−1) + t (a cos(2θ) + b sin(2θ))/2`。先在三系数的单位球面均匀选择方向，再将合成 PV
缩放至一个以零为中心的标量样本的绝对值。极值取自 0 ≤ t ≤ 1 内两个角向包络。参数的编辑模板或构建函数
需要按所声明的单位实现这三个模式。`binds` 用于识别组件、表面与字段，不会自动生成光学面或把面形高度
换算成半径误差。

省略 `physical_groups` 时，独立抽样保留原有 PCG64 序列、参数顺序、CSV 格式和种子重验方式。
分组模式按抽样器版本、批次用途、种子和组 ID 分别建立 PCG64 随机数流。`cohort` 默认为
`development`，独立复核使用 `holdout`。分布和通道不变时，扩大样本量、改变组顺序或调整限值，
共同组同件号的无量纲抽样值保持一致。改变限值后，实际扰动可能不同。`--zero-tolerance` 把实际限值
置零，并保留原始无量纲抽样值。

### 保护声明的限值

同一元件、表面和字段的组合只能绑定一次。同一个径向或面形通道可以关联多个不同元件，但每个元件的
同一表面在该通道中只能出现一次。刚体每个轴使用一个相对变换，`$value` 的倍率为 +1。重复移动或改变
倍率会使记录的带符号偏差与实际移动不符。同一通道作用于多个元件时，为每个元件分别设置参数。

各组的编辑都按参数列表的顺序执行。`set_component_pose` 和 `set_observation_pose` 会整体替换所填写的向量。
同一元件已有平移采样时，后续设置 `position_mm` 会抹掉这次平移，即使占位符位于另一个轴上。
同理，旋转采样后再填写 `quaternion_wxyz` 会抹掉已采样的旋转。规划和归档检查都会拒绝这两种情况。
可以先在共享组中设置绝对位置，再沿其他轴做相对平移。

如果工具能从编辑操作推断字段，显式 `binds` 须与之相符。独立抽样无法隔离 `holdout` 的随机数流，
留出集应使用物理分组。

分组研究固定标称目标与计算预算。参数、启用的补偿器和工况不得使用 `set_target`、`add_target`、
`remove_target` 或 `set_compute_budget`。自定义构建函数为每件返回的 `targets` 和 `compute_budget`
须与标称值一致。原有独立参数研究仍可扫描判定阈值并按种子重验。此时判定条件随样本变化，
结果不能解读为固定阈值下的良率。

## 核对实际扰动

- `sampling.json` 记录分布、限值、单位、通道、绑定、抽样器和 NumPy 版本，以及样本、物理定义和输入的哈希。
  输入哈希包含标称 Project 身份和归一化研究规格。哈希用于发现文件之间的不一致，不能证明整套文件从未被改写。
- `samples.csv` 记录无量纲的 `standard`、实际幅值 `amplitudes`（标量绝对值、向量模或 PV）、
  带符号的逐参数偏差、施加值、单位与逐件哈希。请求标签和已完成的样本记录保留相同的 `physical_sha256`。
- 将重放输出和源研究放在互不包含的目录。重放要求批次用途、种子、件数、组 ID、通道、单位、分布、
  限值、零公差模式、局部编辑定义和施加顺序一致。标称设计移动组件时，同一局部误差仍可随该组件施加。
  依赖外部坐标系的移动还会核对参考姿态。跨设计解释结果时，请核查标称位姿、已有的面坐标和未绑定参数。
  构建函数自行定义参数的物理含义。

```python
from os_optics_kit import tolerance_study as ts

a = ts.read_physical_samples("frozen")
b = ts.read_physical_samples("replay")
comparison = ts.compare_physical_samples(a, b)
assert comparison["pairable"]
print(comparison["different_coordinates"], comparison["same_input"])
```

只读归档时无需 NumPy 或引擎。比较结果列出共同组、双方独有组、变限组、定义变化、标准抽样差异和不匹配的件号。
`all_z_exact` 只检查共同组与共同件号。`pairable` 还要求全部物理身份、抽样器、NumPy 版本和批次用途一致。
两项研究的目标、工况或补偿器是否可比，仍需另行确认。
