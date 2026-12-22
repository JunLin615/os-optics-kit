# 分工况锁焦与逐件验收

[研究](studies.md) · [English](../en/locked-focus.md) · 简体中文

一个公差样本对应一件装配好的产品。要在多个物距上分别选焦，并保持同一件产品的制造误差，声明
`compensation.conditions` 和 `components`。该模式使用一个单位为 mm、标称值为零的相对平移补偿器。
原有 `compensation.objective` 模式可单独使用。`--no-compensation` 只运行装配后的样本。

## 两个光源位置

把示例保存为 `lock.json`。扩束器光源的初始位置为设计坐标 X = −100 mm。第二个工况先把光源移到
−200 mm，再施加焦令。两个工况都从同一个施加过制造误差的 Project 开始。

```json
{
  "design": {"builder": "expander_focus", "arguments": {}},
  "samples": 1, "seed": 19, "max_evaluations": 2,
  "parameters": [{
    "name": "spacing", "unit": "mm",
    "ops": [{"op": "transform", "selector": {"ids": ["L2"]},
             "translation_mm": ["$value", 0, 0]}],
    "distribution": {"kind": "uniform", "low": -0.1, "high": 0.1}
  }],
  "compensation": {
    "compensators": [{
      "name": "refocus", "nominal": 0, "unit": "mm", "bounds": [-1, 1],
      "ops": [{"op": "transform", "selector": {"ids": ["focus"]},
               "translation_mm": ["$value", 0, 0]}]
    }],
    "conditions": [
      {"name": "near", "distance_mm": 100},
      {"name": "far", "distance_mm": 200, "nominal_focus_mm": 0.1,
       "ops": [{"op": "transform", "selector": {"ids": ["SRC"]},
                "translation_mm": [-100, 0, 0]}]}
    ],
    "focus_offsets_mm": [-0.1, 0, 0.1],
    "components": [
      {"target": "spot_radius", "use": "focus", "operator": "<", "threshold": 0.1},
      {"target": "expanded_radius", "use": "acceptance", "operator": ">", "threshold": 0},
      {"target": "waist_location", "use": "diagnostic"}
    ]
  }
}
```

```bash
os-optics-kit tolerance lock.json --out units --evaluator session --no-plots --no-report
os-optics-kit study aggregate units
```

`distance_mm` 记录正物距。根据实际坐标系在 `ops` 中提供建立该工况的原生 `edit` 操作。
可用操作为 `transform`、`set_source_model`、`set_component_pose` 和 `set_observation_pose`。两个不同物距
若对应完全相同的编辑后 Project，或者工况编辑抹掉了抽样扰动，规划器都会拒绝。每个工况的名称必须唯一。

实际焦令由 `nominal_focus_mm`（默认为零）和有界偏移量按十进制相加。比如 0.1 mm 加 0.2 mm
恰好到达 0.3 mm 的行程上限。离散执行器可用 `focus_offsets_mm` 列出
可选偏移量，并列时取排在最前的一项。某个离散焦位因光学实体无效而被引擎拒绝时，试算记录保留该不可行
焦位，并继续检查其余候选。取消或执行失败会终止求焦。未给出列表时，每个工况沿用有界搜索及原有的收敛和边界检查。
求焦失败时保留缺失焦令。每个样本先运行一次装配后的模型，然后**每个工况**各试算所有离散候选
（连续搜索最多 `compensation.max_evaluations` 次），再测一次锁焦结果。工况试算使用内存中的引擎会话。
标称和装配后记录仍使用用户选择的评估器。

## 选择参与判定的分量

每个分量有唯一名称和一种用途。

| `use` | 参与选焦 | 参与光学验收 |
| --- | --- | --- |
| `focus` | 是 | 是 |
| `acceptance` | 否 | 是 |
| `diagnostic` | 否 | 否 |

比较符可选 `>`、`>=`、`<` 或 `<=`，阈值使用目标自身单位。下限的余量等于实测值减下限，上限的余量等于
上限减实测值。求解器将每个选焦分量的余量除以正的 `scale`（默认为该单位的 1），再使其中的最小值最大。
只有精确读数可以参与求解和判定。严格比较时，余量为零即失败。带限定条件的读数仍保留数值与类型，供复查。

例如，探测器信噪比的下界可以满足项目规定的最低要求，但另设的上限判定仍为 `UNKNOWN`。
样本保留目标自身的 `value_basis` 和 `validity`（如有）。同一平面的功率仅有界时，精确的几何读数仍可使用。
旧样本缺少这些字段时，仍按已记录的状态和问题代码判定。需要找回遗漏的限定条件时，请重新读取原运行。

读取单条谱线时，为分量取一个唯一名称，并填写 [MTF](mtf.md) 选择条件。
[消色差成像 Project](../../cases/achromatic-imaging) 支持下面这个分量。

```json
{"target": "axis-d-t", "use": "focus", "azimuth_deg": 0,
 "operator": ">", "threshold": 0.5,
 "mtf": {"observation": "image", "source_id": "SRC", "wavelength_nm": 587.5618,
         "frequency_cyc_per_mm": 20, "direction": "tangential"}}
```

方向可选子午 `tangential` 或弧矢 `sagittal`。光源与波长共同选中一条曲线，频率单位为周/mm。
`field` 和 `azimuth_deg` 只标注已有光线，需要在 Project 中配置对应的光源。检查八个方位时，可将四个
主方位的两个方向都列为 `focus`，四个斜方位的两个方向列为 `acceptance`，另加的边缘采样列为
`diagnostic`。成像采样由 `compensation.imaging` 设置，例如 `launch_grid`、`psf_samples` 和
`psf_half_width_um`。视场和频率来自分量。缺失、匹配不唯一或越出模型适用域的曲线都不能证明通过。
这些结果按单条谱线给出。

当 `system_aperture.object_conjugate` 为 `FINITE` 且高斯光源束腰偏移为零时，成像网格发射平行光。
与[视场点](field-points.md)一致，该光源的 MTF 标为 `FINITE_PUPIL_REQUIRED`。这项读数无法参与选焦
或证明通过。其他光源仍按各自的测量状态处理。

## 联合判定

声明 `compensation.assembly` 后，逐工况按**实际焦令**执行[装配检查](dfx.md)。标称 Project 的哈希必须一致。
用一次沿设计坐标 +Z 的平移移动全部 `moving` 中的组件，且只移动这些组件。工况编辑可以移动光源设置物距，
但必须保留运动组各组件装配后的位姿。标称行程写入 `nominal_focus_mm`。全行程最坏组合的结果单独保留。
可选的内联 `compensation.constraint_policy` 检查已经锁焦的 Project。只有生效的验收规则参与联合判定。

`summary.json` 和标准输出中的 `compensation.joint_acceptance` 分列光学、机械、策略和联合计数。
未启用的检查为 null。装配与验收策略都未启用时，读取光学结果。已知失败优先。若没有失败，缺少焦令、
样本、必需读数或检查时判为 `UNKNOWN`。部分完成的测量可以确证失败，但不能判为通过。
所有请求的产品都计入分母。顶层计数、状态和退出码继续描述
装配后的研究。

`focus:<name>:mm` 和 `condition:<name>:*` 是逐工况列。`joint:outcome` 是每件产品的联合结论。

每个锁焦样本都在执行时保存覆盖请求、读数和焦令的 `result_binding_sha256`，独立抽样也适用。
汇总前会核对这份摘要，缺失或不一致时返回 `STUDY_UNVERIFIED`。运行
`os-optics-kit study run units --resume` 可重算受影响的样本并补齐缺测件。两种评估器都复用完整结果。
常规报告会将旧档中缺少摘要的样本标为 `MISSING`。旧标称件沿用原有的项目和输入身份核对方式。

以下代码只读取归档，先核对记录，再按工况查看分量和余量。

```python
from os_optics_kit.study import aggregate, result_binding, store

plan = store.read_study("units")["normalized"]["compensation"]
request = store.read_request("units", "s0001")
record = store.read_record("units", "s0001")
result_binding.verify_record(request, record, store.sample_dir("units", "s0001"))
unit = aggregate.joint_acceptance(record, plan)
for condition in unit["conditions"]:
    print(condition["name"], condition["focus_mm"], condition["optical"])
```

关联时检查请求哈希、样本 ID、已有的物理样本摘要、方案、工况和锁定焦令。
另做干预试验时，可向 `study.locked_focus.evaluate` 传入按工况名索引的 `fixed_focus_mm`。
缺失的工况不会重新求焦。只有诊断场景可偏离离散网格，且需在执行和汇总时都显式传入
`allow_off_grid=True`，仍然受边界限制。
