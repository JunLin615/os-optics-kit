# 以冷光阑为孔径光阑的制冷 3-5 µm 成像镜头

[English](README.md) · 简体中文 · [智能体案例说明](CASE.md)

一支放在制冷探测器前的四片式 3-5 µm F/2 成像镜头，按直接成像（无二次成像）制冷相机必须的方式布局：
**孔径光阑就是探测器的冷光阑**，位于像方；F 数、入瞳以及前片的尺寸都由这个光阑的位置决定。

![三维视图：九个视场与波长光源、四片透镜、杜瓦窗口、冷滤光片、冷光阑与焦平面](images/iso.png)

| | |
| --- | --- |
| 波段 | 3-5 µm，追迹 3.0、4.0、5.0 µm |
| EFL | 4 µm 下 100.01 mm |
| 探测器 | 320 × 256，像元 15 µm：4.80 × 3.84 mm，半对角 3.073 mm |
| 视场 | 半视场 1.76° = atan(3.073 / 100)，在 0、1.25、1.76° 评价 |
| 冷光阑 | 开口 Ø10.0 mm，CSH = 20.0 mm（到焦平面） |
| 焦比 | F/2 = CSH / D；入瞳 Ø49.8 mm |
| 杜瓦 | 1.0 mm Si 窗口（常温）、9 mm 间隔、0.5 mm Si 冷滤光片基片、0.5 mm、冷光阑 |

## 布局

![沿镜头光轴的截面，真实比例：L1-L4、窗口 L5、冷滤光片 L6、冷光阑与焦平面](images/section.png)

| 片 | 材料 | R1 / R2 (mm) | 中心厚 | 通光半径 | 作用 |
| --- | --- | --- | --- | --- | --- |
| L1 | Si | 294.48 / 370.46 | 10.85 mm | 36.6 mm | 弱正弯月 |
| L2 | ZnSe | 84.41 / 166.75 | 9.30 mm | 33.7 mm | 承担主要光焦度 |
| L3 | CaF2 | -88.70 / -83.72 | 12.00 mm | 30.7 mm | 厚弯月，光焦度近零 |
| L4 | 蓝宝石 | 281.35 / 228.01 | 3.24 mm | 24.3 mm | 弱负：校色差 |
| L5 | Si | 平面 | 1.00 mm | 12.0 mm | 杜瓦窗口，常温 |
| L6 | Si | 平面 | 0.50 mm | 8.0 mm | 冷滤光片基片 |

冷光阑是一块挡板上半径 5 mm 的开口，挡板一直延伸到 12 mm 的冷屏壁：开口外的光被挡住，而不是从旁边绕过去。

## 为什么光阑决定了其余一切

**焦比由光阑及其距离决定。** 光阑位于会聚光束中、其后没有折射面时，充满距焦点 20 mm、Ø10 mm 开口的轴上光锥
F# = CSH / D = 2.0。引擎给出的该光阑一阶像（`system_aperture` 取 `FLOAT_BY_STOP`，`os-optics project pupil`）
是 Ø49.8 mm 的入瞳，从另一侧也得到 EFL / EPD = 2.0。

**入瞳是虚的，而且很远。** 由牛顿公式，位于后焦点前 CSH 处的光阑成像在前焦点之后 EFL² / CSH = 500 mm 处。
引擎给出入瞳在 L1 之后 411 mm（前焦点在 L1 之前 86.5 mm）。因此每个离轴光束在 L1 上都有横向偏移：1.76° 主光线
偏 12.6 mm，于是 Ø50 mm 的光束需要 Ø73 mm 的 L1。这是直接成像制冷布局的代价，也是更大视场要用二次成像、
把真实光瞳像放到冷光阑上的原因。

**窗口是常温的，滤光片是冷的。** 窗口是杜瓦的真空边界，位于冷光阑之前；冷滤光片基片在模型中位于冷光阑挡板之前 0.5 mm 处。两者都是
会聚光束中的 Si 平板，因此都在追迹光路里，设计是透过它们对焦的。

## 引擎给出的结果

每个光源沿其主光线对准入瞳中心，束腰 25.9 mm：引擎的等功率光瞳环因此到达实际入瞳边缘，最外一环落在光阑挡板
上。所以点列目标在每个视场测量的都是完整的 F/2 光锥，而不是近轴核心。每条光线携带相等的光源功率份额，
因此高斯光束越亮处光线越密（在入瞳边缘其强度约为中心的 16 %）：点列 RMS 按光源功率对光瞳加权，比均匀照明光瞳的
RMS 低约 10-20 %。

| 视场 | 3 µm | 4 µm | 5 µm |
| --- | --- | --- | --- |
| 0° | 3.4 µm | 15.7 µm | 4.3 µm |
| 1.25° | 5.0 µm | 13.3 µm | 5.7 µm |
| 1.76° | 7.3 µm | 13.0 µm | 8.2 µm |

九个 `spot_rms_mm` 目标（≤ 0.020 mm）全部 MET。用 `imaging-request.json` 运行 `results imaging`，其发射盘比入瞳宽，
只由冷光阑限定孔径，测得全孔径结果：

| 量 | 3 µm | 4 µm | 5 µm |
| --- | --- | --- | --- |
| 像方 NA | 0.240-0.242 | 0.239-0.241 | 0.240-0.242 |
| Strehl 比 | 0.67-0.86 | 0.10-0.32 | 0.84-0.92 |
| 均匀光瞳的弥散斑 RMS 半径 | 3.9-7.8 µm | 14.6-17.6 µm | 5.0-9.0 µm |

近轴光锥的 NA 为 sin(atan(5 / 20)) = 0.243，测得的 NA 证实冷光阑就是孔径光阑。

**4 µm 是残余。** Si、ZnSe、CaF2 与蓝宝石校正了初级色差，但留下二级光谱：3 µm 与 5 µm 一起对焦，4 µm 的焦点
在其后约 0.08 mm，超出 F/2、4 µm 下 ±0.032 mm 的焦深。消除它需要部分色散不同的材料；本案例保留目录在整个波段
都发布的这四种材料，并写明代价。

运行状态是 `OUT_OF_MODEL_SCOPE`：半径 26 mm 的光束在这些曲率下没有有效的高斯态（`GAUSSIAN_SURFACE_TOO_STRONG`），
引擎因此不给出高斯光束指标。点列与成像量来自追迹的光瞳光线，仍然有效。每种材料都报告
`BULK_LOSS_NOT_ESTABLISHED`：目录中 3-5 µm 的记录有色散而没有实测吸收，各面也未镀膜，因此透过功率是上界。

## 复现

```bash
os-optics project check project.json
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics project pupil project.json --source SRC_f1p76deg_4000nm
os-optics results imaging run --monitor focal_plane --request imaging-request.json
os-optics view run --no-browser --snapshot views --views iso --size 960x540
os-optics view run --no-browser --snapshot views --section ALL --frame=scene --size 1200x420
```

两张图是引擎对 `project.json` 一次运行的快照；在 kit 检出目录中，`os-optics-kit cases images cooled-mwir-imager`
按 `images.json` 的记录重新渲染。`prescription.csv` 带有四种材料的 Sellmeier 系数（抄自公开光学目录），
因此无需目录即可导入：

```bash
os-optics project import-prescription prescription.csv --model-id prescription --glass-source inline
```
