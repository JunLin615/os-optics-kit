# 偶次非球面扩大 5 片镜头的视场：在 f/15.6 下比较

[English](README.md) · [智能体案例说明](CASE.md)

一个可见光波段的 5 片镜头（N-BK7、N-BK7、F2、N-BK7、F2），焦距 50 mm，光阑为 f/3.5，按 25° 半视场布局，
在 486、588、656 nm 三个波长上评价。四个面各带一个偶次非球面：一个 conic 加一个 A4 项。为了说明
非球面到底带来了什么，同样的元件结构又被优化了一遍、但全部为球面，两个版本在**完全相同的条件**下
送进引擎——同一光阑、同一光源、同一预算、同一成像请求。

**这些数字对应的孔径。** 每个光源都是半径 1.6 mm 的准直光束，`imaging-request.json` 只发射一个光束半径
（`launch_radius_beam_radii` 为 1.0），只照亮光阑面积的 5%：引擎给出的轴上 `image_space_na` 为 0.032，即
**f/15.6**。除非注明 f/3.5，本页的 Strehl 比、弥散斑、MTF 与目标都是 f/15.6 下的值。光阑被充满后还剩多少，见
[充满 f/3.5 光阑时](#充满-f35-光阑时)。

![三维视图：九个视场与波长光源、5 片镜头 AS 与像面](images/iso.png)

## 镜头

![沿镜头光轴的截面，真实比例：光阑、L1–L5、像面与追迹光线](images/section.png)

首片之前的光阑半口径 7.143 mm（直径 14.29 mm），光充满它时，这支 50 mm 镜头为 f/3.5。非球面项落在 S1、S3
（前两片的前表面）与 S9、S10（最后一片的两个面）：

| 面 | 位置 | conic | A4 |
| --- | --- | --- | --- |
| S1 | L1 前表面 | −1.7752 | 2.064e−06 |
| S3 | L2 前表面 | 42.8691 | −9.612e−06 |
| S9 | L5 前表面 | 9.6022 | −2.047e−06 |
| S10 | L5 后表面 | 4.0369 | 4.320e−06 |

A4 项确实在做功：在 S10 的 19.98 mm 通光半径上，A4·r⁴ 为 0.689 mm，超过该处基础 conic 面
1.17 mm 垂度的一半，它把球面版修不动的边缘带压了下去。

## 非球面买到了什么

![偶次非球面版在 12.5°、f/15.6 下的衍射 MTF](images/mtf.png)

| f/15.6 下 | 偶次非球面版 | 球面控制版 |
| --- | --- | --- |
| 半视场 | 0、12.5、25° | 0、10、20° |
| 轴上 Strehl | 0.773 / 0.999 / 0.952 | 0.505 / 1.000 / 0.948 |
| 离轴 Strehl | **0.254 / 0.416 / 0.483** | 0.023 / 0.065 / 0.139 |
| 离轴光线弥散斑 | **9.87–11.32 µm** | 23.70–36.59 µm |
| 到达像面的光源 | 9/9，各 14 个量 | 9/9，各 14 个量 |
| KNOWN 量 | 126 个中 110 个 | 126 个中 114 个 |

![f/15.6 下 Strehl 比随视场的变化，偶次非球面版](images/strehl.png)

球面控制版的视场只撑到 20°——再往外它的光线根本到不了像面——而在它 10° 的离轴视场上，Strehl
比也只有 0.023–0.139。非球面版在 12.5°（**再往外 25%**）的视场上保持着 0.254–0.483。轴上两者在 588 与 656 nm
相近，在 486 nm 非球面版更好（0.773 对 0.505）；大的差别在外场。

控制版还付出了另一笔代价：它靠近乎平面的面躲了过去——为撑住 20°，S4 被推到 R = 443 mm、
S10 被推到 R = −794 mm。非球面版的每个半径都落在 −96 mm 到 +173 mm 之间。

![f/15.6 下各视场各波长的光线弥散斑半径，偶次非球面版](images/spot.png)

## 充满 f/3.5 光阑时

`studies/full-stop-request.json` 是同一个请求，只是发射盘为 4.7 个光束半径，于是由光阑本身限制光束（轴上
`image_space_na` 为 0.141，即 f/3.5）。两个版本的像面都留在各自 588 nm 的近轴焦点。486 / 588 / 656 nm 的光线
弥散斑 RMS 半径，单位 µm：

| | 偶次非球面版（0、12.5、25°） | 球面控制版（0、10、20°） |
| --- | --- | --- |
| f/15.6，轴上 | 5.72 / 0.75 / 3.72 | 9.46 / 0.42 / 3.60 |
| f/15.6，中间视场 | 11.3 / 9.9 / 10.6 | 36.6 / 27.6 / 23.7 |
| f/15.6，边缘视场 | 84 / 72 / 61 | 142 / 133 / 129 |
| f/3.5，轴上 | 32.3 / 58.4 / 71.3 | 77.6 / 38.0 / 22.0 |
| f/3.5，中间视场 | 36.3 / 48.9 / 58.7 | 208 / 169 / 153 |
| f/3.5，边缘视场 | 368 / 284 / 235 | 440 / 399 / 380 |

外场的优势仍然成立：非球面版在 12.5° 的弥散斑只有控制版在 10° 的 1/2.6 到 1/5.7。轴上互有胜负：486 nm
非球面版更好，588 与 656 nm 控制版更好。边缘视场通过光阑的光有 62–82% 到达像面，控制版为 66–68%。

两个版本都不是校正好的 f/3.5 镜头。非球面版轴上的波前误差为 1.0–2.5 波 RMS，Strehl 比为 0.006–0.042；在 25°
波前变化太快，光线网格采样不足，引擎拒绝给出衍射量（`PUPIL_UNDERSAMPLED`）。

## 怎么读引擎的判定

已用 os-optics 0.19.0 验证：每个目标与成像量都与 os-optics 0.13.0 的数值相同。Project 声明了其 os-optics 0.13.0 记录隐含的两条假设：真空（`environment.pressure_pa` 为 0）与无吸收玻璃
（`absorption_coefficient_per_mm` 为 0）；否则 os-optics 0.14 在标准空气中传播，并把穿过未声明损耗的玻璃的功率记为未知。执行结果为 COMPLETED（os-optics 0.13.0 为 PARTIAL）：未追踪光探针仍会耗尽预算（`budgets.exhausted` 自 os-optics 0.16 起为
`max_trace_steps`，此前为 `max_paths`；阶段 `untraced_light`），但 os-optics 0.14 不再因该探针把运行判为 PARTIAL；它是独立于已追踪光束的模型。

运行状态是 **FAIL**，`in_model_scope` 是 **false**，这两条都不是在说光学设计的好坏。引擎给出了
两条发现：

- `GAUSSIAN_ABERRATION_DOMINATED`：*"the Engine's pupil rays spread 4.65 times as wide as an
  aberration-free beam with this Gaussian envelope can (… limit 2): the beam is aberration dominated
  and its Gaussian metrics are not valid"*。一个 25° 的宽视场镜头本来就不是高斯光束系统；这条
  发现的意思是**高斯模型不适合描述它**，而不是质量指标。
- `GAUSSIAN_SEVERE_TRUNCATION`：*"aperture truncates 0.1462 of the beam power"*，发生在 L5 后表面，
  即最外场的光束碰到了磨边。

引擎仍然给出的是成像链路本身：`results imaging` 为九个光源各返回 14 个量，**126 个里有 110 个是
KNOWN**——像方 NA、光线弥散斑、波前 RMS 与 PV、Strehl 比、切向与弧矢衍射 MTF 及其极限、50% 与 80%
包围圆半径。它拒绝的 16 个是八个视场的 `geometric_mtf_*` 一对量，理由是 `GEOMETRIC_REGIME_NOT_MET`：
*"diffraction sets the MTF here: read mtf_tangential"*（486 nm 轴上的波前误差 0.0797 波 RMS，小于一个波长）。这与[中波红外案例](../midwave-infrared-imager/README.zh-CN.md)
展示的是同一个边界，只是从另一侧看：在由衍射决定成像的地方（如这里的 f/15.6），光线 MTF 没有意义。

九条目标都是 `spot_rms_mm`、上限 0.05 mm：6 条 MET（轴上 1.00–5.42 µm，12.5° 9.80–11.08 µm），
3 条在 25° 处 UNMET（61.93–86.22 µm）。`expected.json` 如实记录了这个判定。目标读取的是运行自身
对 1.6 mm 光束追迹的弥散斑；上表与弥散斑图读取的是 `results imaging` 的光线弥散斑，它按 `imaging-request.json`
发射自己的光线网格，所以两组数字略有差别。

## 复现

```bash
os-optics project check project.json
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results imaging run --monitor image_plane --request imaging-request.json
os-optics results imaging run --monitor image_plane --request studies/full-stop-request.json
os-optics view run --no-browser --snapshot views --views iso --size 960x540
os-optics view run --no-browser --snapshot views --section ALL --size 1600x700
python figures.py run --out images
```

三维视图与截面是引擎对 `project.json` 一次运行的快照（上面两行 `os-optics view`，选项与记录一致；在 kit 检出中
由 `os-optics-kit cases images aspheric-lens` 按 `images.json` 中的记录原样重新渲染）。`figures.py` 用同一条 `results imaging`
调用从这次运行画出 MTF、Strehl 与弥散斑图（matplotlib 随 `pip install "os-optics-kit[plot]"` 安装）；
球面控制版在本案例中没有 Project，它的数字只留在上面的表里。要运行它，把 `studies/spherical-control.csv` 的
面型写入 `project.json`，把离轴光源绕光阑中心转到 10° 与 20°，并把像面移到 x = 91.7331 mm：这个 Project 重现控制版已记录
的数值，f/3.5 的各行也由它得到。充满光阑的请求约需 4 GB 内存和几分钟。
同一组曲线连同其状态写成表格，并为每个视场和波长各画一张图：
`os-optics-kit mtf run --monitor image_plane --request imaging-request.json --out mtf`。

`data/engine-aspheric.json` 保留 os-optics 0.13.0 对两个设计的历史比较，包括当时的状态、
`reason` 和 `message` 原文。当前案例验证依据为 `expected.json`，不依赖这份历史记录。
`studies/aspheric.csv` 与 `studies/spherical-control.csv` 是两个面型表，
`prescription.csv` 是非球面版，`input_prescription.csv` 是输入处方（不含光阑行）。

`studies/optimize-aspheric.json` 是针对本 Project 的 `os-optics-kit optimize` 规格：五个面型与像面变量，九个光斑目标
作为目标量，近轴 EFL 保持在 50 ± 0.25 mm，玻璃厚度至少 3 mm，并限制渐晕（光斑 RMS 只统计到达的光线）。它约五分钟
完成（150 次引擎计算）；kit 的优化指南用它比较两种求解器：

```bash
os-optics-kit optimize studies/optimize-aspheric.json --out opt
```

面型表可直接导入：

```bash
os-optics project import-prescription prescription.csv --model-id AS
```
