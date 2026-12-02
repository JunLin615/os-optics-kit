# 调制器模板与驱动图样

[os-optics-kit](../../README.zh-CN.md) · [English](../en/modulator.md) · 简体中文

`os-optics-kit modulator` 为 os-optics Project 准备空间光调制器，适用于反射式 LCOS 相位调制器和数字微镜器件
（DMD）。它提供两类输出：

- **模板（profile）**：与厂商无关的器件模板。每个模板写成引擎的 `ModulatorModelV1` JSON（模型类型
  `MODULATOR`），并按已安装引擎的契约校验。
- **图样（pattern）**：按器件的实际像素网格计算的驱动图样。图样可以折叠（wrap）、量化为驱动灰阶，并写成
  NumPy `.npy` 文件。输出给出文件的 SHA-256，以及把文件绑定到已放置元件的 `ModulatorPatternV1` FILE JSON。

图样由命令生成，不保存在仓库中：同一条命令得到相同的字节和相同的 SHA-256。

## 模板

```bash
os-optics-kit modulator profiles --mechanism LCOS_PHASE --wavelength-nm 633
os-optics-kit modulator profile lcos-phase-1920x1200-8um --out slm.json
```

| 模板 | 机制 | 网格 | 像素间距 | 填充率 | 响应或偏转 |
| --- | --- | --- | --- | --- | --- |
| `lcos-phase-1920x1200-8um` | `LCOS_PHASE` | 1920 x 1200 | 8 um | 0.9555 | 450、532、808 nm 的 LINEAR 响应，256 级覆盖 2 pi |
| `lcos-phase-1920x1080-8um` | `LCOS_PHASE` | 1920 x 1080（历史测试尺寸） | 8 um | 0.9555 | 同上 |
| `lcos-phase-3840x2160-3.74um` | `LCOS_PHASE` | 3840 x 2160（4K 级） | 3.74 um | 0.9 | 532、1064 nm 的 LINEAR 响应，1024 级覆盖 2 pi |
| `dmd-1920x1080-7.56um` | `DMD_BINARY_TILT` | 1920 x 1080 | 7.56 um | 0.92 | 绕 45° 对角线 +12 / -12° |
| `dmd-1920x1080-10.8um` | `DMD_BINARY_TILT` | 1920 x 1080（10.8 um 级） | 10.8 um | 0.92 | 绕 45° 对角线 +12 / -12° |

`profiles` 可按 `--mechanism`、`--pitch-um`（0.5 % 以内）和 `--resolution 列数x行数` 筛选，无需安装引擎。
给出 `--wavelength-nm` 时，每个 LCOS 模板给出该波长处的响应（`AT`）或最近的响应（`NEAREST`，附
`offset_nm`）。`profile NAME` 输出校验后的模型、`assumptions` 和该响应选择；`--out FILE` 另把模型 JSON 单独
写入文件。

这些模板是通用模板。状态为 `DECLARED`，即 Project 作者为 Project 中声明的器件给出的值；每个响应的
`data_kind` 为 `ASSUMED`。`assumptions` 列出每个通用取值：

- 填充率；8 um LCOS 取 `(7.82 / 8)^2`，即 8 um 像素、两个方向各有 0.18 um 间隙；
- 被调制的偏振沿 +X；
- 2 pi 的 LINEAR 标定；
- DMD 的偏转几何；
- 未给出的反射率。没有给出反射率时，器件之后的所有功率都只是上限。

有实测数据时，请用产品的实测值替换这些值。

## 图样

```bash
os-optics-kit modulator pattern vortex-blaze --model slm.json --charge 5 --period-px 8 \
  --levels 256 --response model --wavelength-nm 532 --out vortex.npy --png vortex.png
os-optics-kit modulator pattern stripes --profile dmd-1920x1080-7.56um --period-px 4 --angle-deg 45 --out stripes.npy
```

| 类型 | 选项 | 图样 |
| --- | --- | --- |
| `uniform` | `--value` | 每个像素同一相位（rad）；DMD 上为 0 或 1 |
| `blaze` | `--period-px P --angle-deg A --sign 1\|-1` | `sign * 2 pi u / P` |
| `binary-grating`、`stripes` | `--period-px P --angle-deg A --duty D --depth-rad PHI` | 每个周期的前 `D` 部分为 1（LCOS 相位为 `PHI`，默认 pi） |
| `checkerboard` | `--cell-px N --depth-rad PHI` | N x N 像素的方格，像素 (0, 0) 处为 0 |
| `vortex` | `--charge L --centre-mm X,Y` | `L atan2(y - Y, x - X)` |
| `lens` | `--focal-length-mm F --wavelength-nm W --centre-mm X,Y` | `-pi r^2 / (W F)`：F > 0 会聚（折叠后即菲涅耳透镜） |
| `vortex-blaze` | 涡旋和闪耀光栅的选项 | 涡旋加闪耀光栅 |

其中 `u = c cos(A) - r sin(A)`，从像素 (0, 0) 起沿光栅方向计数像素。`c` 为列号，`r` 为行号，行号沿 -Y 增加。
因此 `P` 像素周期的闪耀光栅量化为 `P` 级时，正好是阶梯 `0, 1, ..., P - 1`。DMD 只显示二值类型：`uniform`、
`binary-grating`/`stripes` 和 `checkerboard`。

### 约定

图样采用引擎 `ModulatorModelV1` 的约定。

- 数组为 `[行][列]`。第 `c` 列中心位于 `x = (c - (Nx - 1) / 2) * pitch_x`，第 `r` 行中心位于
  `y = ((Ny - 1) / 2 - r) * pitch_y`。第 0 行在 +Y 侧，第 0 列在 -X 侧：从 +Z（光的入射侧）看、+Y 朝上时，
  像素 (0, 0) 位于左上角。
- 像素把反射场乘以 `exp(+i phase)`。沿 +X 增加的相位把一级衍射偏向 +X；正拓扑荷的涡旋从 +Z 看为逆时针。
- 产品的哪个物理角是像素 (0, 0)，由元件的位姿决定。如果器件会翻转显示的图像，请把这一翻转放进加载的图样。

### 折叠与量化

相位折叠到 `[0, 2 pi)`（`--wrap none` 保留未折叠的相位）。量化为驱动灰阶时使用以下三种响应之一：

- `--response FILE`：LINEAR 或 TABLE 相位响应 JSON（`LinearPhaseResponseV1` / `TabulatedPhaseResponseV1`）。
- `--response model`：器件模型中恰好位于 `--wavelength-nm` 的响应。
- 只给 `--levels N`：在 `--wavelength-nm` 处、N 级覆盖 2 pi 的 LINEAR 响应。

LINEAR 响应中，灰阶 `g` 的相位为 `stroke * g / levels`。默认情况下，每个像素取相位在模 2 pi 意义下最接近
目标的灰阶。这一规则可以反查任意查找表，无论单调与否；恰好相等时取较低的灰阶。`--wrap stroke`（仅 LINEAR）
改用 `round(phase * levels / stroke) mod levels`，即把相位折叠到器件的相位行程。

`quantization.error_rad` 给出显示相位减目标相位（折叠到 `[-pi, pi)`）的均方根、最大值和平均值。理想 LINEAR
2 pi 响应的均方根为 `(2 pi / N) / sqrt(12)`。`response_in_model` 说明器件模型在该波长是否包含同一响应。引擎读取
`LEVELS` 图样需要这个响应；`PHASE_RAD` 图样不需要。

文件默认保存灰阶（`LEVELS`：不超过 256 级为 uint8，否则为 uint16）；`--content PHASE_RAD` 改为保存所选灰阶
对应的相位。未量化的 LCOS 图样为 `PHASE_RAD`（float64），DMD 图样为 `BINARY`（uint8 的 0/1）。

### 文件

- `--out NAME.npy`：NumPy 1.0 格式、C 顺序、小端序，不使用 pickle。文件名必须是引擎接受的 `.npy` 文件名
  （字母、数字、`.`、`_`、`-`）。把文件放在 Project 旁边，并把标准输出中的 `modulator_pattern` 复制到元件中。
- `--png FILE --png-bits 8|16`：用于显示上传的灰度 PNG，第 0 行即图样第 0 行。`PHASE_RAD` 把 2 pi 映射到满量程
  （`round(phase / 2 pi * 2^bits) mod 2^bits`），`LEVELS` 写入灰阶值，`BINARY` 写入 0 或满量程。不做任何
  器件专用的位打包。
- 文件已存在时拒绝写入（`OUTPUT_EXISTS`），除非给出 `--overwrite`。

## Python

```python
from os_optics_kit import modulator as M

model = M.profile("lcos-phase-1920x1200-8um")["model"]
phase = M.generate("vortex", model, charge=5)
levels, shown, error = M.quantize(phase, M.linear_response(256, 532))
data = M.npy_bytes(levels, "LEVELS")
```

`quantize` 和 `npy_bytes` 也接受你自己计算的相位，例如 Gerchberg-Saxton 全息图。

## 退出码

0 为 `COMPLETED`；4 为拒绝，例如 `PROFILE_UNKNOWN`、`PATTERN_KIND_UNSUPPORTED`、`PARAMETER_MISSING`、
`RESPONSE_NOT_AT_WAVELENGTH`、`LEVELS_MISMATCH`、`PATTERN_INVALID`、`OUTPUT_EXISTS` 或
`ENGINE_FEATURE_UNAVAILABLE`（已安装的引擎没有 `MODULATOR` 模型）。
