# 调制器模板与驱动图样

[os-optics-kit](../../README.zh-CN.md) · [English](../en/modulator.md) · 简体中文

`os-optics-kit modulator` 为 os-optics Project 准备空间光调制器，适用于反射式 LCOS 相位调制器和数字微镜器件
（DMD）。它提供两类输出：

- **模板（profile）**：与厂商无关的器件模板。每个模板写成引擎的 `ModulatorModelV1` JSON（模型类型
  `MODULATOR`），并按已安装引擎的契约校验。
- **图样（pattern）**：按器件的实际像素网格计算的驱动图样。图样可以折叠（wrap）、量化为驱动灰阶，并写成
  NumPy `.npy` 文件。输出给出文件的 SHA-256，以及把文件绑定到已放置元件的 `ModulatorPatternV1` FILE JSON。

图样由命令生成，不保存在仓库中：同一条命令得到相同的字节和相同的 SHA-256。

随后用 `place`、`set-pattern` 和 `analyze` 把器件放进 Project、改变它显示的图样，并汇总引擎对一次运行的场分析
（见[放置器件](#放置器件)与[分析](#分析)）。这三个命令需要 os-optics 0.15 或更新版本，即第一个带 `MODULATOR`
模型的引擎。

## 选用哪个包

一般的空间光调制器（SLM）任务只需要 os-optics 引擎和本命令。按器件和问题选择：

| 器件与问题 | 使用 |
| --- | --- |
| DMD（在两个状态间偏转的微镜）：图样、放置、衍射级次、收集功率 | 引擎和 `os-optics-kit modulator`。DMD 中没有液晶，所以 os-optics-lc 永远不适用。案例 `dmd-diffraction-orders` |
| 响应已知的 LCOS：模板的 LINEAR 响应、目录产品（`--sku`），或你自己给出的、来自规格书或实测的 TABLE（`--response FILE`、`--model`） | 引擎和 `os-optics-kit modulator`。案例 `slm-vortex-fourier` |
| 任务明确需要液晶盒物理的 LCOS：指向矢分布、电压或灰阶到相位、液晶盒的相位延迟与偏振特性、按给定相位行程拟合液晶盒 | 可选：由 [os-optics-lc](https://github.com/JunLin615/os-optics-lc#using-with-os-optics) 计算响应表，引擎和本命令再像使用其他响应一样使用它 |

os-optics-lc 是一个独立的库。它的适配器 `os_optics_lc.engine` 返回符合引擎契约的 JSON 文档：
`to_modulator_model(...)` 返回 `ModulatorModelV1`（`LCOS_PHASE`），用于 `place --model`；
`to_phase_response(...)` 返回一个 `TabulatedPhaseResponseV1`，用于 `pattern --response FILE`。引擎按所放置
模型自身的响应读取 `LEVELS` 图样，所以请按要放置的模型中的响应表量化（`quantization.response_in_model` 为 true），
或写成 `--content PHASE_RAD`。这些响应表对应调制轴方向的正入射；斜入射和完整 Jones 结果只留在 os-optics-lc 内部。
它们的 `data_kind` 为 `INDEPENDENTLY_COMPUTED`：是对所声明液晶盒的计算结果，不是产品实测值。请把 os-optics-lc
从 PyPI 安装到 os-optics 所在的环境：

```bash
python -m pip install os-optics-lc
os-optics-kit modulator place project.json --instance-id SLM --model lc_model.json \
  --pattern vortex --charge 5 --response model --wavelength-nm 532
```

Agent 技能给出同样的选择：`os-optics-kit skills show modulator lcos-dmd.md`。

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

有实测数据时，请用产品的实测值替换这些值。任务明确需要由所声明的液晶盒计算 LCOS 响应时，见[选用哪个包](#选用哪个包)；那是计算值，不是实测值。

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

对 `TABLE` 响应，灰阶选择和 `quantization.error_rad` 只看相位。即使某个灰阶的场振幅很小，只要它的相位最接近
目标，仍会选中它。引擎读取 `LEVELS` 时，使用器件响应表中该灰阶的 `amplitude`，表中未给出时取 1。

`quantization.error_rad` 给出显示相位减目标相位（折叠到 `[-pi, pi)`）的均方根、最大值和平均值。理想 LINEAR
2 pi 响应的均方根为 `(2 pi / N) / sqrt(12)`。`response_in_model` 说明器件模型在该波长是否包含同一响应。引擎通过
这个响应读取 `LEVELS` 图样；`PHASE_RAD` 图样不需要。

文件默认保存灰阶（`LEVELS`：不超过 256 级为 uint8，否则为 uint16）；`--content PHASE_RAD` 改为保存所选灰阶
对应的相位。未量化的 LCOS 图样为 `PHASE_RAD`（float64），DMD 图样为 `BINARY`（uint8 的 0/1）。

### 文件

- `--out NAME.npy`：NumPy 1.0 格式、C 顺序、小端序，不使用 pickle。文件名必须是引擎接受的 `.npy` 文件名
  （字母、数字、`.`、`_`、`-`）。把文件放在 Project 旁边，并把标准输出中的 `modulator_pattern` 复制到元件中。
- `--png FILE --png-bits 8|16`：用于显示上传的灰度 PNG，第 0 行即图样第 0 行。`PHASE_RAD` 把 2 pi 映射到满量程
  （`round(phase / 2 pi * 2^bits) mod 2^bits`），`LEVELS` 写入灰阶值，`BINARY` 写入 0 或满量程。不做任何
  器件专用的位打包。
- 文件已存在时拒绝写入（`OUTPUT_EXISTS`），除非给出 `--overwrite`。

## 放置器件

```bash
os-optics-kit modulator place project.json --instance-id SLM --profile lcos-phase-1920x1200-8um \
  --pattern vortex --charge 5 --response model --wavelength-nm 532 --pattern-file slm-vortex.npy
os-optics-kit modulator place base.json --instance-id DMD --profile dmd-1920x1080-7.56um --reflectance 0.88 \
  --face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45 --pattern stripes --period-px 8 --out project.json
```

`place` 通过引擎自己的 Project 操作（`add_optical_model`、`add_component`）添加调制器元件，并在写出任何文件之前
连同图样文件一起检查结果。器件来源三选一：

- `--profile NAME`：kit 模板，用引擎的原生类（`modulator.lcos_phase` 或 `modulator.dmd_tilt`）构建。Project
  得到一个声明模型（`optical_models`，id 为 `lcos` 或 `dmd`，或由 `--model-id` 指定）和一个带 `custom_part`
  的元件。原生类把模型记为引擎的设计取值：状态为 `DESIGN_BASIS`（而非模板的 `DECLARED`），并加上阵列的
  `edge_half_widths_mm`；其余取值与模板相同。
- `--model MODEL.json`：一个 `ModulatorModelV1` JSON，按原样作为声明模型加入。
- `--sku SKU`：目录产品，用当前目录或 `--catalog FILE` 解析；`--catalog-version` 固定发布版本。

引擎按所放置模型自身的响应读取 `LEVELS` 文件。模型必须在量化波长处声明响应，且灰阶数和各灰阶相位（模 2 pi）
须与量化所用响应一致。如果只有其他波长的响应，或灰阶数、相位不符，`place` 和 `set-pattern` 返回 `RESPONSE_NOT_IN_MODEL`。
如果没有任何响应，引擎会拒绝该编辑（`PROJECT_REJECTED`）。两种拒绝都不会更改已有文件。
如果模型声明了多个波长的响应，选择其中一个波长量化不会改变光源波长。引擎按光源波长对应的响应读取已保存的灰阶。
请使用在光源波长下标定的响应表。以下命令适用于光源和标定波长均为 532 nm 的情况。

```bash
os-optics-kit modulator place base.json --instance-id SLM --profile lcos-phase-1920x1200-8um \
  --pattern vortex --charge 5 --response measured_table.json --wavelength-nm 532 --out project.json
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
```

- 配合 `--profile` 时，`--response FILE` 就是所放置器件的响应：它替换声明模型中模板假定的 `phase_responses`，
  模型随后只声明该文件的波长（其他波长的光下 `LEVELS` 图样会被拒绝）。输出在 `device.supplied_response` 中注明，
  `recipe` 记为 `"response": "model"`。模板的其他取值仍是假定值。
- 使用自己的模型时，把 TABLE 写入其 `phase_responses`，再用 `--model M.json --response model`。`set-pattern`
  和目录产品（`--sku`）从不改变模型：使用 `--response model`，或用 `--content PHASE_RAD` 写出另一响应各灰阶的相位。

响应表文件按灰阶给出以弧度计的相位，从灰阶 0 开始：
`{"kind": "TABLE", "wavelength_nm": "532", "data_kind": "MEASURED", "source": "...", "phase_rad": ["0", "0.0246", ...]}`。

`--reflectance R` 为模板或模型声明 LCOS 反射率或 DMD 镜面反射率。不声明时，引擎对器件之后的所有绝对功率只给出
界限（`REFLECTANCE_NOT_STATED`）；相对功率仍然已知。

位姿为 `--position X,Y,Z`，加上 `--quaternion W,X,Y,Z` 或 `--face-beam DX,DY,DZ` 之一。`--face-beam` 让器件面
朝向沿该设计方向传播的光。`--aoi-deg A` 再把它倾斜，使光以偏离面法线 `A` 的角度到达，转轴是器件面内、与其 +X
成 `--tilt-axis-deg T` 的轴（0：绕 X，90：绕 Y，45：对角线）。器件 +X 在面允许的范围内尽量贴近设计 +X。对通用
DMD（绕 45° 对角线 +12°），`--aoi-deg 24 --tilt-axis-deg 45` 让 on 态光沿面法线射出。对 DMD，输出还给出
`mirror_directions`：on 态和 off 态光的出射方向及其与法线的夹角。

图样选项就是上面 `pattern` 的选项，由 `--pattern KIND` 指定种类。`.npy` 文件以 `--pattern-file`（默认
`ID-KIND.npy`）写在输出 Project 旁边，并以 SHA-256 绑定（`FILE`）。`--pattern uniform --value V` 则声明一个
`UNIFORM` 图样，不写文件。不给 `--pattern` 时，LCOS 显示相位 0，DMD 全部微镜为 on。不给 `--pattern` 或使用
`uniform` 时，`--levels` 和 `--response` 文件不会被应用，因此拒绝（`BAD_ARGUMENT`）。输出 Project 为 `--out`
（默认就地修改输入）。输出还给出位姿、`recipe`（图样请求，即案例 `patterns.json` 中的一项）、引擎操作，以及新
Project 与引擎输入的哈希。

`set-pattern PROJECT --instance-id ID --pattern KIND ...` 通过引擎在 `components/ID/modulator_pattern` 上的
`set_value` 操作，改变已放置器件显示的图样。

同名图样文件已存在且字节不同时会被拒绝（`OUTPUT_EXISTS`），除非给出 `--overwrite`。新文件只在引擎接受编辑后的
Project 之后才替换旧文件：被拒绝的编辑不改动任何文件。即使给出 `--overwrite`，写到另一个 Project 文件（`--out`）
的编辑也不能替换输入 Project 仍以不同字节绑定的图样文件（`OUTPUT_EXISTS`，`bound_by`）；请另取 `--pattern-file`。
运行 Project 时把图样文件放在它旁边：`os-optics project run project.json --out-dir run` 会在那里找到它们，也可以用
`--pattern-dir DIR` 指定。运行会把它们复制进运行目录，所以 `run/project.json` 可以再次运行。

套件的命令从所给 Project 的文件夹读取图案文件，并放到自己写出的每个 Project 旁边：`edit --out`、研究的各个样本、
`field-points`、`optimize` 和 `architecture`。目标文件夹中若有同名但内容不同的文件，`edit` 会拒绝替换（`OUTPUT_EXISTS`），
除非加上 `--overwrite`。

## 分析

```bash
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40,6 --top 5
os-optics-kit modulator analyze run --device DMD --collection C --out collection.json
```

`analyze` 对运行中的一个器件执行引擎的调制器场分析（`os-optics results modulator`），并打印简短汇总。输出为
以下之一：

- `--fourier-lens-mm F`（`FOURIER_LENS`）：理想透镜后焦面上的场，在 `±--half-extent-mm` 范围内取 `--samples`
  个点；
- `--orders PX,PY`（`ORDERS`）：以像素计周期的图样的衍射级次，直到 `--max-order`（`N` 表示两个轴相同，`P,Q` 分轴
  给出；默认 3）。级次表的方向格点过多时引擎拒绝（`MODULATOR_FIELD_GRID_TOO_LARGE`），所以每个轴只取所需的级次：
  周期为 P 的轴上，相邻级次相隔 λ/(P·间距)。`dmd-diffraction-orders` 的 8 列条纹用 `--max-order 40,6`：
  两个轴共用一个足以包含 p = 32 的上限（`--max-order 40`）要求 81 × 81 个级次，方向格点超过一次计算的容量
  （os-optics 0.19.0 拒绝；按晶格周期逐个计算这种表的引擎给出相同的级次，但更慢），更小的上限又会漏掉最强级次 (32, −4)；
- `--collection OBS`（`COLLECTION`）：通过运行中某个平面有效区域的功率；
- `--request R.json`：任意引擎请求；以上都不给时为器件平面。

汇总给出功率基准（相对功率除以的量）、入射到阵列上的功率、输出的相对功率与功率，然后按输出给出：

- `FOURIER_LENS`：峰值、质心，以及中心为暗时 `shape` 为 `RING`，并给出沿 u、v 的环直径（质心两侧最亮点的距离）；
- `ORDERS`：最强的 `--top` 个级次（p、q、方向余弦、相对功率）以及所列级次的功率；
- `COLLECTION`：收集到的相对功率与功率。

绝对功率为 `KNOWN`，或为 `BOUNDED` 并附区间和原因。`model_scope` 说明分析是否在模型范围内：超出时为
`OUT_OF_MODEL_SCOPE`，附原因（例如 `NA_ABOVE_SCALAR_LIMIT`、`COLLECTION_NOT_FAR_FIELD`）和未通过的有效性检查，否则为
`IN_MODEL_SCOPE`；焦面峰值和环带带有其所来自的光强图的状态。`--out FILE` 另外写出引擎的完整分析文档。预算使分析中止时
状态为 `INCOMPLETE`（退出码 2）。

## 案例

两个案例使用这些命令，各自由案例脚本对照独立参考检查：

- [slm-vortex-fourier](../../cases/slm-vortex-fourier/README.zh-CN.md)：1920 x 1200 LCOS 上的 +5 阶涡旋。焦面环
  与 Hankel 积分相差 0.04 % 以内，缠绕数为 +5（反向为 -5），8 像素闪耀光栅的一级落在其符号所指的一侧。
- [dmd-diffraction-orders](../../cases/dmd-diffraction-orders/README.zh-CN.md)：7.56 µm DMD 在 24° 入射下显示
  4 on/4 off 条纹。on 态和 off 态光遵循反射定律，每个微镜状态送出其微镜接收的光，级次与阵列因子乘微镜包络的
  结果相差 1 % 以内，在远场移动的孔径依次收集到一个级次、什么也没有、下一个级次。光线追迹只把微镜之后的功率给成
  上界（晶格把光衍射到光线追迹不跟踪的级次中）；案例把它们与衍射分析对比。

案例不提交图样文件。`patterns.json` 保存图样配方，`project.json` 绑定每个文件的 SHA-256。
`os-optics-kit cases patterns NAME --dest DIR` 重新写出它们。`cases verify` 会重新生成它们，把每个 SHA-256 与
`project.json` 比较，并在任何运行之前把差异报告为 `MISMATCH`。整数图样（`LEVELS`、`BINARY`）在各平台上字节相同。
由浮点相位算出的灰阶仍可能不同：当 `atan2` 或某个取整步骤落在灰阶边界一个 ulp 以内时。

## Python

```python
from os_optics_kit import modulator as M

model = M.profile("lcos-phase-1920x1200-8um")["model"]
phase = M.generate("vortex", model, charge=5)
levels, shown, error = M.quantize(phase, M.linear_response(256, 532))
data = M.npy_bytes(levels, "LEVELS")
```

`quantize` 和 `npy_bytes` 也接受你自己计算的相位，例如 Gerchberg-Saxton 全息图。

```python
from os_optics_kit import modulator_place as mp

recipe = mp.pattern_recipe("vortex", params={"charge": 5, "wavelength_nm": 532}, response="model",
                           file_name="slm-vortex.npy")
mp.place("project.json", "SLM", profile="lcos-phase-1920x1200-8um", pattern=recipe)
pose = mp.facing_pose((0, 0, -1), aoi_deg=24, tilt_axis_deg=45)  # 四元数、轴、镜面反射方向
summary = mp.analyze("run", "SLM", {"output": {"kind": "FOURIER_LENS", "focal_length_mm": 100}})["summary"]
```

## 退出码

0 为 `COMPLETED` 或 `EDITED`；2 为 `INCOMPLETE`（分析被预算中止）；4 为拒绝。拒绝代码包括 `PROFILE_UNKNOWN`、
`PATTERN_KIND_UNSUPPORTED`、`PARAMETER_MISSING`、`RESPONSE_NOT_AT_WAVELENGTH`、`LEVELS_MISMATCH`、
`RESPONSE_NOT_IN_MODEL`、`PATTERN_INVALID`、`OUTPUT_EXISTS`、`DUPLICATE_ID`、`MODEL_NOT_RESOLVED`、`NOT_A_MODULATOR`、`PROJECT_REJECTED`、
引擎分析拒绝（例如 `MODULATOR_FIELD_COLLECTION_OBSTRUCTED`），以及 `ENGINE_FEATURE_UNAVAILABLE`（已安装的引擎
没有 `MODULATOR` 模型）。
