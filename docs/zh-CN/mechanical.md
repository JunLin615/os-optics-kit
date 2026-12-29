# 找出挡光位置，修改装配并复查

[os-optics-kit](../../README.zh-CN.md) · [English](../en/mechanical.md) · 简体中文

主光线能穿过这片光阑，但有 36 条瞳面采样光线打在孔壁上。扩大通光孔后，再把光阑向透镜移动。
两个位置的采样光线都能通过，螺钉头却限制了行程。`mechanical check` 读取已校验的光学运行记录，
通过独立的 [OS Mech](https://github.com/JunLin615/os-mech) 进程测量 CAD 实体，保留原有光学结果。

## 复现实例

在 [Engine](https://github.com/JunLin615/os-optics)、[Kit](https://github.com/JunLin615/os-optics-kit)
和 [OS Mech 及其五金件工具包](https://github.com/JunLin615/os-mech/tree/main/kit) 当前源码目录的共同上级目录中操作。
使用 CPython 3.11–3.14 和全新的输出目录。无需下载元件目录、安装浏览器自动化工具或全局安装软件。
逐条运行检查，`narrow` 和 `travel` 预期返回退出码 1。

### Linux

```sh
python3 -m venv .opt
python3 -m venv .mech
.opt/bin/python -m pip install ./os-optics ./os-optics-kit
.mech/bin/python -m pip install ./os-mech ./os-mech/kit
kit=.opt/bin/os-optics-kit
mech=.mech/bin/os-mech
"$kit" mechanical example demo
.mech/bin/os-mech-kit run demo/hardware_request.json
"$kit" mechanical check demo/run demo/before.json demo/scene.json --out chief --mech "$mech" --ray-index 0
"$kit" mechanical check demo/run demo/before.json demo/scene.json --out narrow --mech "$mech" --view --allow-export
"$kit" mechanical check demo/run demo/after.json demo/scene.json --out open --mech "$mech" --view --allow-export --compare narrow
"$kit" mechanical check demo/run demo/after.json demo/travel.json --out travel --mech "$mech"
```

### Windows x64 · PowerShell

```powershell
py -3.13 -m venv .opt
py -3.13 -m venv .mech
.\.opt\Scripts\python.exe -m pip install ./os-optics ./os-optics-kit
.\.mech\Scripts\python.exe -m pip install ./os-mech ./os-mech/kit
$kit = '.\.opt\Scripts\os-optics-kit.exe'
$mech = '.\.mech\Scripts\os-mech.exe'
& $kit mechanical example demo
& .\.mech\Scripts\os-mech-kit.exe run demo/hardware_request.json
& $kit mechanical check demo/run demo/before.json demo/scene.json --out chief --mech $mech --ray-index 0
& $kit mechanical check demo/run demo/before.json demo/scene.json --out narrow --mech $mech --view --allow-export
& $kit mechanical check demo/run demo/after.json demo/scene.json --out open --mech $mech --view --allow-export --compare narrow
& $kit mechanical check demo/run demo/after.json demo/travel.json --out travel --mech $mech
```

### 解读结果

示例追迹一束通过直径 20 mm 平面非球面单透镜的 532 nm 光。每次检查在相应目录下生成 `report.json`，
重点查看 `by_path`、`events`、`checks` 和独立的 `optical_status`。

| 目录 | 通光孔半径 / 光阑位置（mm） | 预期实体测量结果 | 退出码 |
| --- | --- | --- | --- |
| `chief` | 2.5 / 13 | 只检查 `beam#0/0`，通过 | 0 |
| `narrow` | 2.5 / 13 | `baffle` 挡住 36 条光路，61 条通过 | 1 |
| `open` | 5 / 13 | 97 条全部通过。光阑与镜座间隙 5 mm，与两颗螺钉的间隙各 2 mm | 0 |
| `travel` | 5 / 10 | 97 条全部通过。与 `bolt_L`、`bolt_R` 的干涉体积各约 5.4331 mm³ | 1 |

打开 **`open/index.html`**，以相同取景比较两个版本及测量结果。选择 **Explore in 3D** 后点选光阑。
在 `narrow/report.json` 中，光路 `beam#0/96` 的第 2 号线段穿过约 2.414756 mm 的材料。
装配世界坐标系下的入点为 (−1.034793, −3.861900, 33)，出点为 (−0.965807, −3.604440, 35.4)，
单位为 mm。各区间的 `thickness_mm` 沿光线测量，光阑本身的轴向厚度为 2.4 mm。

`before.json` 和 `after.json` 只改变了 `parts.iris.parameters.bore`。若要试验其他半径，请编辑副本，
指定新的输出目录并重复检查。探索行程极限时保持 0.5 mm 的间隙要求。运动检查验证了从 18 mm 移到
13 mm 的全程中光阑与两颗螺钉的间隙。移到 10 mm 时，终点出现干涉，首次接触的位置仍未确定。
光路仅在选定的终点受检。可选的五金件命令可复现 `parts.M3` 保存的名义螺钉模型。示例省略了螺纹、
倒角、导向与固定结构，不能据此批准采购。

### 将选中的三角形投影到 CAD 面

在 `narrow/view.html` 中点击机械零件表面，将 **Display mesh pick** 中的 JSON 保存为 `pick.json`。
使用同一 Mech 可执行文件运行 `os-optics-kit mechanical pick demo/before.json narrow pick.json --mech PATH`。
[OS Mech](https://github.com/JunLin615/os-mech/blob/main/docs/observation.md) 在已保存的位姿下重新生成网格并校验标识。
面内唯一投影返回 `ok`（退出码 0）、世界坐标点 `point_mm` 和单位外法向量 `normal`。
棱边或接缝有歧义时可能返回 `unknown`（退出码 3）。查看 `reason`，改选面内远离边界的点。
修改几何、位姿或更换后端后需重新生成视图。

## 用于自己的设计

针对选定的配置运行 `os-optics project run project.json --out-dir RUN`，保留清单与完整的 `ray_data.json`。
准备以 mm 为单位的可信 [OS Mech 装配](https://github.com/JunLin615/os-mech/blob/main/docs/kinematics.md)
和一个场景 JSON 文件。运行
`os-optics-kit mechanical check RUN assembly.json scene.json --mech PATH --out evidence`。
下列最简场景可搭配示例装配使用。

```json
{
  "state": "nominal",
  "frame": {"origin": [0, 0, 20], "x": [0, 0, 1], "z": [0, 1, 0]},
  "roles": {"cell": "obstacle", "bolt_L": "obstacle", "bolt_R": "obstacle", "baffle": "obstacle"},
  "positions": {"baffle": 13}
}
```

- 运行记录决定实际光学配置，`state` 为该工况命名。修改光学系统后重新追迹。
- `frame` 从 DESIGN 映射到装配世界坐标。指定 DESIGN 原点的世界坐标（mm）以及正交单位轴
  `x` 和 `z`，另一轴为 y = z × x。此处 DESIGN 的 +X 对应世界坐标的 +Z。
  保留光路顶点的 DESIGN 坐标。观察网格的顶点已经在世界坐标系中。
- 给**每个实例**指定一个角色。只有 `obstacle` 参与遮挡检查，至少指定一个。
  将无需检查遮挡的实体标为 `optical` 或 `reference`。
- 可选的 `positions` 用实例 ID 指定关节绝对坐标，单位为 mm 或度，未指定时取装配声明值。
  在 `requirements` 中加入完整的[装配要求](https://github.com/JunLin615/os-mech/blob/main/docs/motion.md)
  文档以检查成对间隙或指定的运动路径。运动路径检查仅覆盖机械运动，每个相关位姿都应另查光路。
  可用 `gauges` 传入含同名数组的原生[量规请求](https://github.com/JunLin615/os-mech/blob/main/docs/gauges.md)
  对象，独立设置世界坐标系中的量规。注意区分间隙下界与实测值。
- `--mech` 接受可信的可执行文件路径或其环境中的 Python 解释器，默认在 PATH 中查找 `os-mech`。
  找不到时请单独安装，也可先用 [optical-paths](optical-paths.md) 导出光路。
  `--timeout` 默认为每项操作 120 秒。
- 仅在有权导出全部几何和证据（含比较时的上一版输入）时使用 `--view --allow-export`。
  敏感数据保留在本地。供应商目录或交互预览权限不代表可以单独导出网格。省略这两个选项可跳过网格和 HTML。

### 关联引擎装配方案

可用 `bindings` 提供完整的装配方案修订记录和从 Mech 实例 ID 到**已放置条目 ID** 的一一映射。
同一 SKU 的多件实物也需各自映射。以下 Python 示例假定已将场景和装配加载为字典，
并将 `mech_path` 设为可信可执行文件路径。请换用实际的条目和实例 ID。

```python
import json
from pathlib import Path
from os_optics_kit.mechanical import check
from os_optics_kit.mechanical.bindings import plan_frames

plan = json.loads(Path("PLAN/plan.json").read_bytes())
frames = plan_frames(plan)
scene["frame"] = frames["frame"]
scene["bindings"] = {"plan": plan, "occurrences": {"ring_A": "mnt-1", "ring_B": "mnt-2"}}
report = check(Path("RUN"), assembly, scene, out=Path("evidence"), mech=mech_path)
print(report["status"], report["bindings"])
```

若顶层零件按相应基准建模，`frames["items"]["mnt-1"]` 给出它的世界坐标系。子件需计入父件和关节变换。
Kit 校验修订记录完整性、Project 与配置、已绑定的验证记录和实际位姿。查看 `bindings.run_binding`。
位置一致不能证明形状相同。保留方案记录的状态，包括 `INCOMPLETE`。另有组合快照时，
请用引擎的 `assembly plan compose reopen` 复查。

## 证据和适用范围

- `report.json` 记录运行、装配、位姿和查询标识。单独查看 `optical_status`。
  机械结果 `BLOCKED` 或 `FAIL` 退出码为 1，`UNKNOWN` 为 3，`CLEAR` 为 0。失败与未决项可同时存在。
  `not_run` 表示相应的装配或量规检查没有执行。输入无效时退出码为 4。
- `packet.json` 保存[有限光路](optical-paths.md)、筛选和排除记录。按光路 ID 将 `metadata.rays`
  与 [`paths.json`](https://github.com/JunLin615/os-mech/blob/main/docs/probes.md) 关联。
  线段从 0 开始编号。可重复指定 `--ray-index` 选取光线，或用 `--per-group N` 分组抽样。
  摘要记录不含瞳面采样。样本通过不能证明整束光畅通，也不能给出光通量。应在临界光孔附近加密瞳面采样，
  并检查相关视场与波长。
- `assembly.json` 是原生**报告**。另行保存输入装配。按需查看 `gauges.json`，生成视图后还可查看
  `observation.json` 和 `view.html`。三角网格仅供显示。
- 使用 `--compare PREVIOUS_DIR` 时保持相同的运行记录、工况标签、已配准光路包和角色。
  需要比较视图时两次检查都加 `--view`。查看 `comparison.path_changes`，对照相同的机械要求。
  保留两个目录。每次检查均在运行目录之外指定新的输出路径。
- Agent 可用 `os-optics-kit skills show mechanical` 阅读参考页，或运行
  `os-optics-kit skills install --dest SKILLS_DIR --only mechanical,optical-paths,optomechanical-assembly` 安装。
