# 单片镜组装入镜筒后的热漂移

[研究](studies.md) · [English](../en/thermal-study.md) · 简体中文

用 `os_optics_kit.study.thermal.plan_thermal_study` 比较同一 Project 在不同均匀温度下的目标读数。
这项研究按需启用，保留原 Project 及其目标，其他研究的默认行为也不变。

## 示例

在安装了引擎的 Kit 仓库根目录运行。示例使用[柱面光片案例](../../cases/cylindrical-light-sheet)的副本和
**合成系数**。新增目标读取束腰相对随镜筒移动的观测面的有符号距离，2 mm 容差仅供本例使用。

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from os_optics_kit.study import aggregate_generic, execute_study
from os_optics_kit.study.thermal import Expansion, plan_thermal_study

doc = json.loads(Path("cases/cylindrical-light-sheet/project.json").read_text(encoding="utf-8"))
glass = doc["model_materials"][0]
glass["thermo_optic"] = {
    "kind": "SCHOTT_DN_DT", "d0": "0.00002", "d1": "0", "d2": "0", "e0": "0", "e1": "0",
    "lambda_tk_um": "0.1", "reference_temperature_c": "20", "valid_temperature_c": ["0", "45"],
    "basis": "Synthetic index law for this example only",
}
doc["targets"].append({"target_id": "focus", "metric": "waist_distance_y_mm",
                       "observation_id": "nominal-focus", "unit": "mm", "target_value": 0, "tolerance_abs": 2})

with TemporaryDirectory() as folder:
    study = plan_thermal_study(
        folder, doc, [20, 40, 50], datum_z_mm=20,
        barrel=Expansion(22, (0, 60), "Synthetic barrel"),
        expansion_by_material={glass["material_id"]: Expansion(8, (0, 60), "Synthetic lens")},
    )
    execute_study(study)
    rows = aggregate_generic(study)["rows"]
    for row in rows:
        drift_um = None
        if rows[0]["target:focus:exact"] and row["target:focus:exact"]:
            drift_um = round((row["target:focus"] - rows[0]["target:focus"]) * 1000, 3)
        print(row["param:temperature_c"], row["thermal_coverage"], row["solid_status"], drift_um)
```

末列是相对 20 °C 的束腰距离变化量，单位为 µm。参考温度下为零，40 °C 时约为 30 µm。
50 °C 时几何仍然有效，但折射率修正已经超出声明的温度范围，因此漂移量保留为未知值（`None`）。
示例仅对精确读数求差。

需要保留研究时，将临时目录换成空的输出目录。规划完成后可用 `os-optics-kit study run DIR` 执行并汇总。
每个请求保存参考 Project、温度、基准位置、热膨胀数据及其依据。这些输入参与续跑时的请求哈希计算。
追迹样本保存该工况实际使用的 `project.json` 与运行目录。在 `sample.json` 查看实体检查问题，
在 `table.csv` 查看目标值，缺测和越界原因见 `thermal_reasons`。

## 温度与装配基准

图纸温度取 `environment.temperature_c`，引擎默认 20 °C。各工况均从原图纸独立计算。
即使缺少膨胀数据，参考温度也直接运行原 Project。气压保持不变。引擎按工况温度计算空气折射率与原材料色散，
沿用真空波长、折射率约定、材料自身的参考温度和适用波段。

为镜筒及每个实际用到的 `material_id` 提供线膨胀系数（ppm/K）、有效温度闭区间（°C）及来源或假设。
尺寸倍率为 `1 + ppm_per_k × 10⁻⁶ × (T − 图纸温度)`。若镜筒倍率为 `b`，镜片两面轴上顶点中点
`m` 移至 `datum_z_mm + b × (m − datum_z_mm)`。镜片绕该中点按自身倍率 `f` 自由膨胀，
曲率半径、厚度和口径均乘以 `f`。矢高满足 `z_new(r) = f × z_old(r/f)`，因而 `p` 次项系数乘以
`f^(1-p)`，圆锥常数保持不变。简单光阑随镜筒膨胀，观测面随镜筒平移且保持原孔径尺寸。外部光源固定。

## 解读工况

| `thermal_coverage` | 含义 |
| --- | --- |
| `REFERENCE` | 原图纸温度和几何 |
| `DEFINED` | 膨胀和折射率数据覆盖所需温区。引擎仍会检查光学适用范围。 |
| `UNKNOWN` | 缺少系数、折射率温度模型或有效温区。缺少膨胀数据时填写 `None` 或省略相应材料键。 |
| `OUT_OF_MODEL` | 温区超过声明范围，或尺寸倍率不为正。 |

离开参考温度后，各基材须提供带 `valid_temperature_c` 的 `SCHOTT_DN_DT` 或带 `temperature_k_range` 的
`TEMPERATURE_SELLMEIER`。膨胀系数填零表示明确假设尺寸不变。凡是能构造几何的工况，研究都会调用引擎
对实际光学实体重新检查，包括折射率未知的情况。`solid_status` 独立于温度数据覆盖情况。
几何无法构造时记录 `NOT_CHECKED`。实体无效时报错。接触关系未定或温度数据缺失时不计算目标值。
所有无法追迹的工况都不会沿用名义光学结果。

适用对象为沿 +Z 共轴安装、均匀且各向同性的声明单片，可附简单光阑。一次只处理一个配置。
对于多配置 Project，用 `os_optics.local` 中的 `load_project(doc).configured(id).payload()` 取得所需配置。
暂不支持胶合组、倾斜安装、晶体或梯度介质、自由曲面和异形开口。模型未考虑温度梯度、镀膜变化、应力、
预紧力和镜筒自身的力学行为。光学实体互不干涉不能证明机械配合合格或满足无热化公差。
