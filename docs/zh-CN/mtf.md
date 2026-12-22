# 成像运行的光学 MTF

[os-optics-kit](../../README.zh-CN.md) · [English](../en/mtf.md) · 简体中文

`os-optics-kit mtf` 把引擎的成像分析整理成一张 MTF 表和一个 JSON 文档，并为各条谱线和请求的多色合成结果分别绘图。
数值全部来自引擎（`os-optics results imaging`、`RunResults.imaging`）：本工具只读取、标明状态并绘图，
自己不计算任何 MTF。

它只给出光学 MTF：不含像素孔径、不含采样，也不是斜边 SFR。实测 SFR 用
[`os-optics-kit sfr`](sfr.md)；设计侧 SFR（光学 MTF × 像素孔径）见 JunLin615/os-optics#42。
这里没有 PASS/FAIL，也没有目标；设计循环中的 MTF 下限是 `optimize` 和
[评估适配器](evaluation-adapter.md) 的约束。

## 运行

从已保存的运行出发（在进程内运行一次成像分析）：

```bash
os-optics project run project.json --out-dir run
os-optics-kit mtf run --monitor image_plane --request imaging-request.json --out mtf
```

分析结果保存为 `mtf/imaging.json`。读取已保存的分析时，无需重新运行引擎。指定 `--run` 时，
分析文档必须同时给出 `engine_input_hash` 和 `run_result_hash`，且两项都与运行一致。
如果旧文档的运行标识不完整，省略 `--run` 即可单独查看。

```bash
os-optics results imaging run --monitor image_plane --request imaging-request.json > imaging.json
os-optics-kit mtf --imaging imaging.json --run run --out mtf
```

带配置（configurations）的 Project 的运行，每个配置各有一个运行目录：用 `--configuration ID`
指定（不指定时命令列出所有配置 id，代码 `CONFIGURATION_REQUIRED`）。`--no-figures` 只写表和文档，
不需要 matplotlib。`--theme presentation|report|FILE` 和 `--set KEY=VALUE`（例如
`--set language=zh-CN`）按[演示](presentation.md)中的方式设置图的样式。输出目录必须是新的或空的；
`--overwrite` 会替换其中本命令自己写的文件。

请求就是引擎的成像请求（`os-optics schema imaging-request`）。有两项设置决定表格是否符合预期：

- `frequencies_cyc_per_mm`：不设置时，每条谱线有自己的频率轴（从 0 到其截止频率 2 NA/λ 的
  33 个点），各谱线的行不对齐。
- `fields`：不设置时，引擎只分析在观测面孔径内到达的光源。被观测面孔径截掉的谱线，本工具都列为
  `OUTSIDE_ACTIVE_AREA`（RUN 模式，或 `--imaging` 加 `--run`）；要分析它，在 `fields` 中写明该视场，
  或加大观测面孔径。

快速镜头需要较密的 `launch_grid`：太稀时引擎拒绝给出衍射 MTF（`PUPIL_UNDERSAMPLED`），表中会写明。

## 多色传递函数

运行前先用 `os-optics schema imaging-request` 确认引擎支持 `polychromatic`。
若缺少该选项，请在 Kit 环境中安装包含这一功能的[引擎源码](https://github.com/JunLin615/os-optics)。
若两个仓库并排放置，可在 Kit 环境的仓库根目录执行 `python -m pip install -e ../os-optics`。
PyPI 的 0.18.0 引擎支持默认单色分析，收到多色合成请求会明确拒绝。用 `--imaging` 和 `--no-figures`
读取已保存的分析文件时，只需安装 Kit。

在 Kit 仓库根目录把下面的消色差镜头请求保存为 `color.json`。三个权重按 `wavelengths_nm`
给出的顺序排列。省略 `spectral_weights` 时采用光源各谱线的相对功率。

```json
{
  "fields": ["SRC"],
  "polychromatic": true,
  "wavelengths_nm": [486.1327, 587.5618, 656.2725],
  "spectral_weights": [1, 2, 1],
  "frequencies_cyc_per_mm": [0, 10, 20, 40],
  "launch_grid": 40,
  "psf_samples": 128,
  "psf_half_width_um": 80
}
```

```bash
os-optics project run cases/achromatic-imaging/project.json --out-dir run-color
os-optics-kit mtf run-color --monitor image --request color.json --out color --no-figures
os-optics-kit mtf --imaging color/imaging.json --out color-replay --no-figures
```

读取合成结果时请明确选取 `SRC#poly`。`SRC#0`、`SRC#1`、`SRC#2` 仍沿用各自的频率轴
和归一方式。多色结果没有单一波长，CSV 中该列留空，几何与衍射极限曲线的状态均为 `ABSENT`。
`mtf.json` 中的多色条目保存光谱、参考谱线、带符号的 `otf` 数对 `[实部, 虚部]` 以及
各档网格的 `sampling`。两档均可用时，`absolute_difference` 记录逐频绝对差。
启用绘图后，`mtf-SRC-poly.png` 中的虚线表示粗网格结果，下图给出各频率处两档网格的绝对差。
读取样本时请同时查看返回的状态。

回放时会核对观测面、所选光源的谱线及权重、频率轴和最细网格。若有各谱线的复数传递函数，
还会核对保留相位的加权和。证据不一致的合成曲线返回 `NO_CURVE`，原始单色曲线仍可单独读取。

```python
from os_optics_kit import imaging_results as ir

doc = ir.load("color/imaging.json")
mtf = ir.curve(doc, "SRC#poly", "mtf", "tangential")
otf = ir.curve(doc, "SRC#poly", "otf", "tangential")
print(ir.value_at(mtf, 40), ir.otf_at(otf, 40))
print(ir.spectral_sampling(doc, "SRC#poly")["absolute_difference"])
```

请求了多色合成却找不到对应条目时，状态原因是 `POLYCHROMATIC_MISSING`。
合成被拒绝且没有频率轴时，可在 `not_analysed` 查看引擎给出的原因与网格诊断。
例如，`COATING_OUT_OF_RANGE` 表示光瞳样本超出镀膜数据或声明的有效范围。
超过共同奈奎斯特频率的样本为 `null`。Kit 不会用单色幅值补算缺失的多色结果。

## 读取结果

`mtf.csv` 中每条谱线 × 方向 × 该谱线频率轴上的每个频率占一行：

| 列 | 含义 |
| --- | --- |
| `field` | 单色谱线（如 `SRC#0`）或多色结果（如 `SRC#poly`） |
| `source_id`、`wavelength_nm` | 光源和该谱线的真空波长 |
| `direction` | `tangential`（子午）或 `sagittal`（弧矢） |
| `frequency_cyc_per_mm` | 引擎的频率，cycles/mm |
| `mtf`、`diffraction_limited_mtf`、`geometric_mtf` | 引擎的数值，原样写出 |
| `*_status` | 该值存在或缺失的原因（见下表） |
| `unit` | `1`：MTF 是调制度之比 |

| 状态 | 有值 | 含义 |
| --- | --- | --- |
| `KNOWN` | 是 | 引擎的数值 |
| `NOT_CONVERGED` | 是 | 网格加密后差异超出容差，或粗网格无法解析 |
| `BEYOND_NYQUIST` | 空 | 高于 PSF 图的奈奎斯特频率 |
| `OUT_OF_MODEL_SCOPE`、`UNKNOWN`、`NOT_COMPUTED` | 空 | 引擎拒绝给出该曲线；原因见 `mtf.json` |
| `ABSENT` | 空 | 分析中没有这条曲线 |
| `NO_CURVE` | 空 | 数组或频率轴缺失、无效，或多色曲线引用了错误的数组 |

被拒绝的曲线一律不写出，即使引擎的 JSON 为它保留了数组（例如超出适用范围的几何 MTF，或替代光瞳下的曲线）。
`os_optics_kit.mtf.read_csv(path)` 读回的记录与写出的完全相同。

`mtf.json`（schema `os-optics-kit.mtf`，版本 1）包含：

- `input`：模式（`run` 或 `imaging`）、运行、观测面、配置、分析文件及其 sha256、请求文件；
- `identity`：运行的身份（`RunResults.identity()`：各哈希、引擎构建、目录）和分析的身份
  （`identity.physical`、请求、分析版本）；
- `conventions`：本页的约定，以及引擎自己对像面和方向的说明；
- `lines`：每条谱线的波长、像点（`reference` 为 `CENTROID` 或 `CHIEF`、`point_mm`、`image_axis`、
  `tangential_axis`）、PSF 窗口的光能占比和奈奎斯特频率，以及每条曲线的状态、原因、模型依据、
  收敛情况和数值类型（只有可用曲线带数值）；
- `not_analysed`：不是光束光源的视场（`FIELD_NOT_A_BEAM_SOURCE`）、没有到达的谱线（`NO_ARRIVAL`）、
  请求了却没有得到谱线的视场或波长（`NO_LINE`、`WAVELENGTH_NOT_ANALYSED`），以及被截掉的谱线
  （`OUTSIDE_ACTIVE_AREA`）；
- `counts` 和 `files`。

每张单色图 `mtf-<source>-<index>.png` 画出子午和弧矢 MTF（实线）及其衍射极限（虚线）。没有数值的曲线不画，
并在图中注明；未收敛的曲线会加标注。

当每条谱线的子午和弧矢 MTF 都是 `KNOWN` 且没有遗漏时，状态为 `COMPLETED`（退出码 0），否则为
`INCOMPLETE`（退出码 2，文件照常写出）。拒绝时退出码为 4，stderr 上给出 JSON 错误：
`BAD_ARGUMENT`、`OUTPUT_EXISTS`、`IMAGING_INVALID`、`MONITOR_NOT_FOUND`、`CONFIGURATION_REQUIRED`、
`IMAGING_RUN_MISMATCH`、`RUN_UNREADABLE`、`ANALYSIS_REFUSED`（附引擎的 `engine_code`）、
`PLOT_EXTRA_MISSING`。

## 约定

- 成像分析沿用光源设定的波前。几何孔径分析中的有限物距不会自动改变该波前。
- 单色 MTF(0) 等于 PSF 窗口内的光能占比。计算 `#poly` 时，引擎逐色按零频归一，
  在同一像面上保留每条谱线的相位，加权合成复 OTF 后再取模，因此保留横向色差。
  两种结果都不包含像素响应。
- PSF 和 MTF 位于过参考点、垂直于该谱线像方轴的平面上，而不是倾斜的探测器平面。子午方向是像面法线
  在该平面上的投影；在轴上即像面的 u 轴。

## 验证

以 os-optics 0.15.0 记录。sonnar-telephoto-lens 案例（85 mm，f/2.4，0°、7°、14° 视场，587.56 nm，
使用案例自己的请求）：

| 谱线 | 方向 | MTF 20 | MTF 40 | MTF 100 | 40 处衍射极限 | 几何 MTF |
| --- | --- | --- | --- | --- | --- | --- |
| SRC0#0（0°） | T | 0.9015 | 0.7039 | 0.0995 | 0.9267 | `OUT_OF_MODEL_SCOPE` |
| SRC1#0（7°） | T | 0.6699 | 0.3491 | 0.1069 | 0.9266 | 40 处 0.3188 |
| SRC1#0（7°） | S | 0.3762 | 0.0597 | 0.0240 | 0.9260 | 40 处 0.0624 |
| SRC2#0（14°） | T | 0.7158 | 0.5533 | 0.3352 | 0.8680 | `OUT_OF_MODEL_SCOPE` |

表中数值与引擎的数组逐一相等（在保存的分析 `tests/data/mtf-sonnar-imaging.json` 上测试）。在 achromatic-imaging 案例上（使用案例的请求，轴上三条谱线），本命令的 24 个 MTF 值与案例记录的
`data/snapshot.json` 完全相同，例如 40 cycles/mm 处 486 / 588 / 656 nm 的 0.6891 / 0.6323 / 0.5889。
sonnar-telephoto-lens、aspheric-lens 和 midwave-infrared-imager 三个案例的绘图脚本现在在进程内运行分析，
并通过同一个读取模块读取，重新绘制的图与记录的图逐字节相同。一个引擎测试在 achromatic-imaging 的
Project 上运行一次本命令，检查只运行了一次分析、表格与直接调用 `RunResults.imaging` 的结果相同、
从保存的 `imaging.json` 重新运行得到同样的表，以及被篡改的文档会被拒绝。

## 在 Python 中复用

```python
from os_optics_kit import imaging_results, mtf

document = mtf.imaging_of("run", "image_plane", {"frequencies_cyc_per_mm": [10, 20, 40]})
for row in mtf.rows(document):          # mtf.csv 的记录
    print(row["field"], row["direction"], row["frequency_cyc_per_mm"], row["mtf"], row["mtf_status"])
curve = imaging_results.curve(document, "SRC#0", "mtf", "tangential")
imaging_results.value_at(curve, 20.0)   # (数值, 状态)：必须是该谱线自身频率轴上的频率
```

`imaging_of(run, monitor, request, saved=FILE)` 读取已保存的分析并与运行核对，而不是重新运行；
`mtf.analyse(out_dir, ...)` 就是整个命令。

相关：JunLin615/os-optics-kit#31、JunLin615/os-optics#42。
