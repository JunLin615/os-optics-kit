# 几何图像仿真

[English](../en/image-simulation.md) · 简体中文

`os-optics-kit image simulate` 用已保存光学系统的全采样光瞳对角域图像成像。引擎在多个视场点追迹直接几何光路，生成浮点探测器图像。落在探测器内的光线按照实际位置贡献权重，PSF 宽尾也参与成像。探测器窗口外的权重单独记在能量收支表里。

用 `python -m pip install "os-optics-kit[image]"` 安装 PNG 读写依赖。命令需要具备几何 PSF 追迹和图像仿真功能的引擎构建版本。较早的构建会返回 `ENGINE_FEATURE_UNAVAILABLE`。

## 运行

```bash
os-optics project run project.json --out-dir run
os-optics-kit image simulate run chart.png --source SRC --monitor IMAGE \
  --field-width-deg 8 --field-height-deg 6 --rgb-wavelengths-nm 656.3 546.1 486.1 \
  --width 1800 --height 1200 --pixel-pitch-mm 0.008 --out image-result
```

- 输入为单帧不透明 PNG，每通道最多 8 位。命令统一按 sRGB 解释 PNG 像素，并转换为线性值。其他色彩编码的 PNG 请先转换成 sRGB。`--rgb-wavelengths-nm` 按 R、G、B 顺序指定所选光源中已配置的三条不同谱线。
- 视场宽度和高度以度为单位，表示以光源轴为中心的完整角域。输入图像从左向右朝光源局部 +x 方向，最上方一行位于局部 y 的正侧。
- 探测器宽和高分别为列数和行数。`--pixel-pitch-mm` 指定方形像元间距。探测器窗口中心为观察面的局部坐标 `(--center-u-mm, --center-v-mm)`，默认 `(0, 0)`。输出图像列朝 +u 方向增加，最上方一行在探测器中心的 v 正侧。镜头处方可能形成倒像。
- 默认 PSF 网格包含 5 × 5 个视场点，每个视场点和每条谱线的光瞳每轴采样 64 点。可调整 `--field-grid-x`、`--field-grid-y` 和 `--launch-grid`，检查图像和能量收支是否收敛。引擎在可行时根据光学模型确定有限的发射半径。需要显式给出时使用 `--launch-radius-beam-radii`。
- 默认 `--weighting transmitted` 按每条通过光线的光学透过率计权。`--weighting uniform` 使通过的每个光瞳样本等权，用于几何对照。多配置运行使用 `--configuration ID` 选择配置。

## 读取结果

| 文件 | 内容 |
| --- | --- |
| `image-linear.npz` | `pixels` 是形状为 `(行数, 列数, 波长数)` 的浮点数组，其值为每个像元内的积分权重。另含 `wavelengths_nm` 和四组逐谱线收支数组。 |
| `image-simulation.json` | 运行标识、输入哈希、光源和观察面 ID、光线采样方式、探测器几何、能量收支和输出哈希。 |
| `preview.png` | 8 位 sRGB 预览。线性增益固定为 `曝光 × 探测器像元数 / 角域面积（度²）`，之后进行显示截幅和编码。目视对照时使用相同设置。 |

光源输入表示每平方度角坐标的相对线性场景权重，引擎按输入像元覆盖的角域面积积分。对每条谱线，`launched_weight` 为入射场景权重，`transmitted_weight` 为到达像面的直接几何权重，`inside_weight` 和 `outside_weight` 分别为探测器窗内、窗外的权重，两者之和对应到达像面的权重。`pixels` 沿行列求和得到 `inside_weight`。曝光只影响 `preview.png`，可用 NPZ 或 JSON 量化低强度宽尾。

该模型覆盖无穷远角域场景的直接几何成像。按需要选择探测器范围和采样密度，检查收敛后再分析细微差异。
