# 从光线追迹到装配检查

[os-optics-kit](../../README.zh-CN.md) · [English](../en/optical-paths.md) · 简体中文

用 `optical-paths` 导出光线的有限线段，供装配检查定位光路与壳体、压边或挡板的交点。每个光学工位单独导出。
小开口可能放过主光线却挡住边缘光线。接近通光极限时，应加密瞳面采样，覆盖相关视场和波长。

已有引擎运行目录和 CAD 装配时，可[检查实体并在三维视图中定位挡光位置](mechanical.md)。

## 光片示例

从 Kit 仓库根目录运行，使用新的输出目录。这里假设装配坐标系与 DESIGN 坐标系重合。

```sh
os-optics project run cases/cylindrical-light-sheet/project.json --out-dir sheet-run
os-optics-kit optical-paths sheet-run/ray_data.json --source sheet-v1 --state nominal \
  --frame '{"origin":[0,0,0],"x":[1,0,0],"z":[0,0,1]}' \
  --expected-surfaces '["CYL/S1","CYL/S2"]' --observation-id nominal-focus --out sheet-paths.json
```

命令行输出简短的执行结果，把完整光路写入文件。相同输入通过 Python 得到相同结果。

```python
import json
from pathlib import Path
from os_optics_kit.optical_paths import optical_paths

frame = {"origin": [0, 0, 0], "x": [1, 0, 0], "z": [0, 0, 1]}
rays = json.loads(Path("sheet-run/ray_data.json").read_bytes())
packet = optical_paths(rays, source="sheet-v1", state="nominal", frame=frame,
                       expected_surfaces=["CYL/S1", "CYL/S2"], observation_id="nominal-focus")
assert packet == json.loads(Path("sheet-paths.json").read_bytes())
print(packet["metadata"]["coverage"]["delivered"])
```

这个示例导出 97 条光路，包括 1 条主光线和 96 条瞳光线。文件给出从 DESIGN 毫米坐标到装配世界坐标的右手坐标变换。
`origin` 是世界坐标中的原点，单位为 mm。单位向量 `x` 与 `z` 垂直，`y = z × x`。顶点保持 DESIGN 坐标，
在机械检查时只做一次变换。

使用单独安装的 OS Mech 时，准备匹配的装配和一份 JSON 映射表，给**每个实例 ID** 指定
`obstacle`、`optical` 或 `reference`。只有 `obstacle` 参与遮挡检查。例如只有外壳和柱透镜的模型
可以用 `{"housing":"obstacle","CYL":"optical"}`。运行
`os-mech paths ASSEMBLY PACKET --roles ROLES [--position NAME=NUMBER] [--out FILE]`，
用 `sheet-paths.json` 替换 `PACKET`，选定与光学工位相符的机械位姿。Kit 不导入 OS Mech。

## 选择原生记录

所有入口都需要 `source`（证据标识）、`state`（光学配置）和 `frame`。JSON 参数可以直接给出，也可以写成
`@FILE`。对于保存的结果，`project=...` 或 `--project FILE` 会记录调用者指定的 Project 摘要。
这一关联由调用者声明。导出前还应验证运行文件的完整性和时效性。

| 输入 | 选择和证据 |
| --- | --- |
| 完整或摘要版 `ray_data.json` | `ray_indices=[0]` 选择主光线。正整数选择瞳光线。摘要版只有主光线。`pupil_sampling` 分别记录声明的采样数和实际保留数。瞳光线可能比主光线提前停止，`end`、`end_surface_id` 和 `counted_with_chief` 与所属光路的终止信息分别保存。 |
| `os_optics.local.trace_system_pupil` 的返回值 | 成像检查可按实际镜组指定 `observation_id="image"` 和 `expected_surfaces=["L/S1","STOP/stop","L/S2"]`，要求同一路径在目标观测面被计数，之前的物理面顺序完全相符。各偏振分支单独保留。逸出光线最后的无界延伸不贡献线段。 |
| 原生 Project 和 `sequential=...` 或 `--sequential @launch.json` | 给出顺序追迹发射条件，例如 `{"observation_id":"image","wavelength_nm":550,"origins_mm":[[0,0,-20]],"directions":[[0,0,1]]}`。可给引擎传入 `optical_axis` 和 `stop_surface_id`。只恢复 `trace.passed` 的光线。逐面把 `continue_rays` 的局部交点还原到 DESIGN 坐标，与裁剪追迹的像面位置、方向核对，无衍射面时还会核对光程。到达像面本身不能证明被探测器有效面接纳。 |
| 原生 `simulation_result.json` 和 `crossing_spans={"exit":[-1,2]}` 或 `--crossing-spans @spans.json` | 对每个被计数的 `sampled_light` 交点，沿记录方向投影到相对 `exit` 观测面法向偏移 −1 mm 和 +2 mm 的两个平面。先确认该区间内是直线传播。不同观测面的线段彼此独立，不跨越折射、衍射或反射拼接。 |

无论观测面原先用 `DESIGN` 还是 `DEVICE_LOCAL` 声明位姿，引擎返回的原点和坐标轴都已换算到 DESIGN。
吸收面上被计数的交点，要求每个偏移量除以 `direction_n` 后都不大于零。
`direction_n` 为正时用 `[-1,0]` 取入射侧，为负时用 `[0,1]`。越过吸收点的区间以 `past_absorber` 排除。

## 分支和覆盖范围

默认向上追溯到源头。在每个分支点，只取父路径到共同面的那一段，比对采样身份、位置和有定义的累计光程。
这能处理同一分光面被两次经过的情况，也能接续光栅的父路径和衍射级次。用 `join=False` 或
`--branch-local` 可只导出各分支本身记录的部分。对提供了原生出射方向的线段，Kit 逐段核对下一交点，
包括继承的父路径。位移误差大于 0.0000001 mm 时，以 `direction_mismatch` 排除该光路。这能识别
主光线被挡后切换到另一条样本的情形。`directions_checked` 记录核对的段数。
光线记录 2.1 中，若拼接后的主光路包含仅供参考的点，即使方向检查通过，也会以 `nonphysical_chief` 为由排除整条光路。光线记录 2.0 没有这些标志。
`terminations=["DETECTED"]` 选取到达探测器的光线。提前在其他面终止的瞳光线会记为
`termination="STOPPED_AT_SURFACE"`，主光线的终止情况保留在 `path_termination`。
`wavelengths_nm` 可选定发射线或探测波长。在命令行可多次使用 `--termination`、`--ray-index` 和
`--wavelength-nm`。面序和目标观测面分别用 `--expected-surfaces`、`--observation-id`。
物理面序不含观测面。对没有单条光线计数标志的 ray_data，只能确认几何相交。

默认保留所有符合条件的路径。`per_group=N`（`--per-group N`）按光源、波长、终止类型、观测面、
面序及顶点数分组，每组最多保留 N 条。先在顶点坐标空间选择最接近均值的光路，再依次选择与已有集合
距离最远的光路。几何样本条数不能直接换算成功率或概率。

- `os-mech/polyline-set/1` 保存来源、坐标变换、单位、`path_ids` 和对应的 `paths`，各路径用
  `vertices_mm` 给出顶点。`metadata.rays` 按 ID 保留原始身份、命中面和终止情况。SHA-256 摘要基于按键排序、
  无空格、转义为 ASCII 的 JSON。顺序发射条件和 Project 分开记录摘要。
- `metadata.coverage` 给出总记录、可用、已交付和排除的路径数。一次发射可能有多支。
  `counted_without_full_train` 统计被计数却不符合必经面序的瞳光路。值为 null 表示没有执行该检查。
  `metadata.excluded` 保留光阑裁剪、缺失交点、分支歧义、抽样省略等原因。
  长度不超过 0.000002 mm 的线段无法用于探测，整条相关光路会被排除。
- 没有可用路径时，`OpticalPathError.metadata` 保留证据。命令行返回退出码 4 并在标准错误流给出
  `NO_OPTICAL_PATHS`。无效输入也返回 4。两种情况都不会写入新文件。
- 退出码 0 只代表完成导出。下游全部通过时，结论也只覆盖这些有限线段和指定位姿。
  光束包络、收敛性、功率和制造公差需要单独核查。光学件或光源设置变化后要重新追迹。
