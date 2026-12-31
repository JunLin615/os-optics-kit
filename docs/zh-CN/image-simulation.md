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

## 检查场景采样

PNG 像素转换为线性值后，表示角坐标中每平方度的相对权重密度。默认将每个像素的全部权重（密度 × 角域面积）集中在像素中心。刻意模拟离散点源时保留 `--source-subdivisions 1`。对于连续分布的场景，这种中点近似即便在总能量正确的均匀场中也可能产生假亮点或波纹。仅增加视场或光瞳采样无法细化场景网格。

使用 `--source-subdivisions N` 可将每个像素视为密度恒定的区域，在 N × N 个子格中心分别放置原权重的 1/N²。这样可保持角域范围和入射权重，不会增加场景细节。场景采样的工作量随 N² 增长。N > 1 时，全图细分后最多允许 8,388,608 个采样点。

1. 保持 PNG、角域范围、光学系统、PSF 采样和探测器不变。依次尝试 N = 1、2、4、…，分别保存到不同目录。
2. 按波长比较 `image-linear.npz` 中测量区域的像元值，包括边缘和精细结构。检查连续多次细分后的变化是否满足所需精度，同时核对能量收支。若先达到资源上限，收敛性仍未验证。
3. 分别检查视场网格、光瞳和探测器采样。像面比例或模糊程度变化后，重新检查场景采样。

`COMPLETED` 表示文件已写入。命令不会自动验证收敛性。摘要和清单均包含 `source_sampling` 和警告，警告也会写入标准错误流。程序根据各波长下 PSF 网格相邻视场点的主光线落点，估算场景沿各轴的最大投影步长，以探测器像元间距为单位。步长超过一个像元间距会提示网格较粗。光学模糊可能减弱波纹，步长较小也仍可能存在误差。

## 读取结果

| 文件 | 内容 |
| --- | --- |
| `image-linear.npz` | `pixels` 是形状为 `(行数, 列数, 波长数)` 的浮点数组，其值为每个像元内的积分权重。另含 `wavelengths_nm` 和四组逐谱线收支数组。 |
| `image-simulation.json` | 运行标识、输入哈希、光源和观察面 ID、光线采样方式、探测器几何、能量收支和输出哈希。 |
| `preview.png` | 8 位 sRGB 预览。线性增益固定为 `曝光 × 探测器像元数 / 角域面积（度²）`，之后进行显示截幅和编码。目视对照时使用相同设置。 |

对每条谱线，`launched_weight` 为入射场景权重，`transmitted_weight` 为到达像面的直接几何权重，`inside_weight` 和 `outside_weight` 分别为探测器窗内、窗外的权重，两者之和对应到达像面的权重。`pixels` 沿行列求和得到 `inside_weight`。曝光只影响 `preview.png`，可用 NPZ 或 JSON 量化低强度宽尾。

该模型覆盖无穷远角域场景的直接几何成像。按需要选择探测器范围和采样密度，检查收敛后再分析细微差异。
