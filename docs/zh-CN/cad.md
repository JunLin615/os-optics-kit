# CAD 导入与导出

[os-optics-kit](../../README.zh-CN.md) · [English](../en/cad.md) · 简体中文

`os-optics-kit cad` 读取零件的 CAD 文件，写出原生 os-optics Project，由引擎的非序列光线追迹器追迹。它接受 STEP
（`.step`、`.stp`：AP203、AP214、AP242）、IGES（`.iges`、`.igs`）和 STL（`.stl`，ASCII 或二进制）文件，并把其中
的实体做成两类零件：

- **光学元件**（透镜、窗口片、柱面镜、锥透镜、胶合透镜、反射镜、棱镜）：按 CAD 面所描述的精确曲面（平面、球面、
  柱面、锥面）写成引擎的声明式光学模型，材料使用你指定的玻璃。
- **机械件**（镜架、透镜套筒、光阑、针孔、支杆）：写成一个由平面小面组成的不透明实体，吸收它遇到的每一条光线。
  CAD 零件留有开口的地方光束通过，碰到金属的地方光束被挡住。

这些零件可以单独组成一个 Project，也可以按你给出的位置加进现有 Project（光路平台）的副本中。Project 旁边的报告
逐个列出文件中的每个实体：它得到的角色、它的曲面以及曲面的确定方式和精度，以及哪些实体没有导入、原因是什么。

## 安装

在有对应 wheel 的平台上，`python -m pip install os-optics-kit` 会随套件一起安装 CAD 后端：Open CASCADE 的
[`cadquery-ocp-novtk`](https://pypi.org/project/cadquery-ocp-novtk/) 绑定，适用于 Windows x64、macOS（Apple
芯片和 Intel）以及 Linux x86_64 或 aarch64（glibc 2.28 及以上）上的 CPython 3.11 到 3.14。它负责读取 STEP 和 IGES
并做三角化。STL 不需要后端。其他平台上 STEP 和 IGES 会被拒绝，代码为 `CAD_BACKEND_MISSING`；STL 仍然可用。

## 查看文件

```bash
os-optics-kit cad inspect lens-in-mount.step --report lens-in-mount.inspect.json
```

`inspect` 不写 Project。它给出文件的长度单位（`file_unit`、`scale_to_mm`；STL 不声明单位，`unit_assumed` 为 true，
可用 `--units mm|cm|m|um|in` 指定）、各个实体（`B1`、`B2`……及其装配名称和路径），以及每个由其面构成光学元件的
实体所构成的元件：类型、光轴和各个曲面。报告列出每个面（`F1`、`F2`……）的曲面类型、面积和外法线；`--body` 和
`--reflect` 使用这些编号。

## 导入

```bash
os-optics-kit cad import lens-in-mount.step --material N-BK7 --out lens.json
os-optics project run lens.json --out-dir run
os-optics-kit summary run
os-optics-kit view lens.json --run run
```

`IMPORTED`（退出码 0）写出 Project 和报告（`--report`，默认是 `--out` 旁边的 `lens.cad-report.json`）。
`INCOMPLETE`（退出码 2）写出已导入的零件，并在 `not_imported` 中列出其余实体；使用该 Project 之前先读报告中的
代码。拒绝（退出码 4）时不写任何文件，并在 stderr 输出 JSON `error`。

当文件中有透镜且导入结果自成一个 Project 时，会沿透镜光轴加一束准直高斯探测光，并在透镜的近轴后焦点处放一个
观察面（报告中的 `probe`；`--no-probe` 则不加），因此 Project 可以直接运行。探测光不属于 CAD 文件，它的元件说明
写明了这一点。没有透镜时不加光源：应把零件加到光路平台中。

### 角色

每个实体都有一个角色：`--role ROLE` 设置所有实体，`--body B2=ROLE` 设置单个实体。

| 角色 | 实体成为 |
| --- | --- |
| `auto`（默认） | 其面构成光学元件且你指定了玻璃时，成为该光学元件；识别为光学元件却没有指定玻璃时拒绝（`MATERIAL_REQUIRED`）；其他实体成为机械件 |
| `auto`，多个实体中的平板或多面体 | `--material` 未指定实体时拒绝（`ROLE_REQUIRED`）：平板可能是窗口、棱镜或金属，请说明是哪一种 |
| `lens`、`window`、`prism` | 由你指定玻璃的透射光学元件；其面不构成光学元件时拒绝（`OPTIC_NOT_RECOGNIZED`） |
| `mirror` | 一个反射面（理想反射：CAD 文件不说明镀膜），位于 `--reflect B1=F3` 指定的面上，或实体唯一的弯曲候选面上 |
| `mechanical` | 不透明机械实体的一部分 |
| `ignore` | 不导入（在报告中列出） |

玻璃从不从 CAD 文件中读取，即使文件写了材料名：机械 CAD 模型无法可靠地说明玻璃、色散和适用波段。请指定材料：
`--material N-BK7` 用于所有光学元件，`--material B2=CDGM:H-K9L` 用于单个实体；可以是已安装目录能解析的名称
（另一个目录用 `--catalog FILE`），也可以是 Project 模型材料 JSON 文件。识别为光学元件但应保持不透明的实体，用
`--body B2=mechanical`。

每个绑定都必须按给出的方式使用，否则不写出任何文件（退出码 4）：文件中没有的实体编号是 `BODY_NOT_FOUND`；同一实体
给了两个不同的值是 `BINDING_CONFLICT`；给反射镜、机械件或忽略的实体指定材料，给机械件或忽略的实体指定反射面，
不带实体的 `--material` 没有实体采用，或者不添加探测光束时给了 `--wavelength-nm`（`--no-probe`、`--into` 或没有透镜），
都是 `BINDING_UNUSED`。你绑定了玻璃或反射面的实体，如果其面不构成光学
元件，则不导入（附 `OPTIC_*` 代码），绝不会改为不透明机械件导入。在有透镜和镜架的文件中，不带实体的 `--material`
让镜架保持为机械件，报告给出警告 `MATERIAL_NOT_APPLIED`。材料文件和 `--catalog` 都是输入：任何输出都不会覆盖
它们，即使加了 `--overwrite`。

### 精确与近似

光学元件只由解析曲面写出。以平面、球面、柱面或锥面存储的面记为 `ANALYTIC`。很多导出程序把这类面存成 B 样条曲面；
与平面、球面、柱面或锥面的偏差在 `1e-4 mm` 以内的，记为 `RECOGNIZED`，并给出测得的最大偏差。其他面（非球面或
自由曲面）会以 `OPTIC_NOT_ANALYTIC` 拒绝，除非给出 `--fit-aspheres`；拟合出的偶次非球面记为 `FITTED`，附带残差
（也在拟合所用子午线之间的子午线上测量，因此非旋转对称的面会被拒绝），并始终标明是拟合结果。对非球面而言，厂商的光学处方（`os-optics-kit import-prescription`）是更好的来源。

CAD 实体不说明通光孔径，因此每个曲面的孔径取整个面。引擎的外形是以光轴为中心的圆或矩形，因此导入会用平行于光轴的
直线网格测量每个实体（胶合组中的每个元件）未覆盖外形的面积比例。光学面范围内超过 2% 的面积未覆盖时拒绝
（`OPTIC_NOT_RECOGNIZED`），而不是在零件没有材料的地方写出玻璃或反射面：带切边或定位平边、多边形或偏离光轴的外形、
孔或槽。在透镜元件各光学面范围内穿过其全部光学面的直线不能再穿过该元件的其他面，因此玻璃内部的封闭空腔、胶合面上的气穴也算作未覆盖。较小的
缺口，以及只位于矩形四角（保护性倒角、圆角）或所有光学面以外（两个光学面都未覆盖的法兰上的平边）的缺口会保留，并给出警告
`OUTLINE_PAST_PART` 及其比例；柱面镜的外形说明（`OUTLINE_APPROXIMATED`、`OUTLINE_NOT_CENTRED`）已说明该面积时，比例
记在该说明中，`OUTLINE_PAST_PART` 只说明透镜凸轮廓以内的缺口（凹口）。零件在该处有材料、但光学曲面被另一个面限定时（柱面槽旁的平台、反射镜面上的凹坑），
或缺口相对整个外形小到不必说明、但在某个光学面范围内占比更大时（反射镜镀膜面上的小孔），模型把该曲面延续过去，并给出警告 `SURFACE_PAST_FACE` 及其比例；反射镜的模型只有镀膜面，超过 2% 时拒绝。反射镜的圆形边缘是容纳镀膜面的旋转面；实体其他位置的
孔或凸台不会被当作边缘。曲面按光线经过的顺序写出：取最大分量为正的光轴方向，或用
`--axis-direction X,Y,Z`（CAD 坐标系）指定。

透镜边缘的倒角或斜边不建模。没有一个面伸到边缘时，延伸其中一个曲面到边缘，另一个曲面在自身边缘之外保持平直，
即模型填满倒角。被延伸的曲面选在玻璃两端边缘平面之内的那个，这样靠在边缘上的镜座与模型接触的位置和与 CAD 玻璃
接触的位置相同。若没有这样的曲面（两面都朝玻璃外弯，如双凹透镜），报告给出警告 `EDGE_PAST_RIM` 及模型超出边缘的
距离；在那里被拒绝的重叠会说明它可能来自模型（`model_past_rim`）。

机械件按 `--deflection MM` 三角化（默认 0.05 mm，即小面到 CAD 面的最大距离；小面数量超出引擎限制时会放粗，报告
中会说明）。相互接触或重叠的实体先合并为一个。布尔合并即使完成也可能出错（一个内外翻转的碎片、漏掉某个实体或其凸出部分、
在没有实体的地方多出材料），因此合并结果先与各实体核对，通过后才代表它们：每个实体的体积为正；总体积介于最大实体的体积与
各实体体积之和之间（容差为总和的 0.1%）；在每个实体最多 256 个面上，各取一个距该面为实体包围盒对角线 0.1% 的内侧点和外侧点，
再加上实体内部 4 x 4 x 4 网格上的点，它们必须分别落在合并结果之内和之外。小于这些点间距的特征可能检测不到。核对失败时各实体
分别网格化，报告给出原因，随后仍相互重叠的实体单独再合并一次（同样核对）；重叠仍超出小面偏差的实体被拒绝
（`MECHANICS_OVERLAP`）。每个实体的小面所围体积必须与其所代表实体的体积相符（误差不超过弦偏差的两倍乘以实体面积），否则这些
实体分别网格化或被拒绝（`MECHANICS_NOT_SOLID`）。模型给出其 `max_chord_deviation_mm`。STL 文件不说明精度：请给出
`--chord-deviation MM`（导出公差），或对小面就是其真实表面的多面体零件给出 `--facets exact`。

### 把零件加入光路平台

```bash
os-optics-kit cad import mount.step --into bench.json --position 0,0,40 --quaternion 1,0,0,0 --out bench-mount.json
os-optics project run bench-mount.json --out-dir run
```

`--into` 通过引擎的 Project 操作把零件加入 `bench.json` 的副本（原文件不变），并用引擎检查结果。`--position` 和
`--quaternion` 把 CAD 坐标系放进平台的设计坐标系（`x_bench = R(q) x_cad + p`，长度单位 mm，四元数顺序
`W,X,Y,Z`）。`--name` 设置新元件编号的前缀（默认取文件名）。之后照到镜架上的光束在那里被吸收，穿过其内孔的光束
继续传播。

### 报告

`<stem>.cad-report.json`（schema `os-optics-kit.cad-report`，版本 1）包含：

- `bodies`：每个实体的类型（`SOLID`、`CLOSED_SHELL`、`OPEN_SHELL`、`MESH`）、面、曲面类型、包围盒、体积、角色，
  以及 `imported`；未导入时附 `code` 和 `message`。
- `elements`：每个光学元件的类型、模型与实例编号、材料、位姿、曲面（`face_id`、`kind`、`basis`、
  `deviation_mm`、`radius_mm`、孔径）和 `accuracy`。
- `mechanics`：每个不透明零件一项，包括其实体、三角形数、追迹的平面片数、`deflection_mm`、
  `measured_deviation_mm`、`max_chord_deviation_mm` 和说明。
- `probe`、`compute_budget`（机械件的平面片数超过引擎默认追迹上限时会提高）和 `check`：引擎对写出 Project 的
  检查结果。

## 导出透镜零件

`cad export` 方向相反：它取 Project 中的透镜元件，写出加工厂据以报价和加工的文件。对每个选中的玻璃元件，它写出名义
透镜的 STEP 实体，以及一份标注尺寸和公差的图纸（两种格式：用于打印的 PDF 和用于编辑的 DXF），另加 `export.json`：

```bash
os-optics-kit cad export design.json --lens L1 --lens UNIT/L4 --out parts --spec spec.json
```

第一个参数是 Project 文件或已保存的运行目录（读取其 `project.json`）；对有多个配置的 Project，用
`--configuration ID` 选定一个配置。

### 选择透镜

`--lens` 接受元件 ID，可重复给出，也可用逗号分隔：

| ID | 选中 |
| --- | --- |
| `L1` | 一个组件的透镜 |
| `UNIT/L4` | 复合单元的一个成员（阵列单元 ID，如 `UNIT/LA_0_1`，选中其阵列成员） |
| `D1`、有多个玻璃间隔的 `UNIT/L4` | 胶合组的每片玻璃，各为一个零件：沿光线方向依次为 `D1:G1`、`D1:G2`…… |
| `D1:G2` | 胶合组中的一片玻璃 |
| `UNIT` | 该单元的所有透镜成员 |

Project 中没有的 ID 会使请求被拒绝（`ELEMENT_NOT_FOUND`，并列出已有的透镜 ID），不写出任何文件。不是透镜的元件
（光阑、反射镜、棱镜），或导出无法表示其几何的元件，按其 ID 报告为 `UNSUPPORTED` 并给出问题，不为它写文件；其他
元件照常导出：

| 问题 | 元件 |
| --- | --- |
| `THIN_LENS_HAS_NO_BODY` | 理想或查表薄透镜：没有曲面和厚度 |
| `SURFACE_SHAPE_UNSUPPORTED` | Zernike、XY 多项式、双锥面、环面曲面、奇次非球面项或显式声明的平坦边缘 |
| `CLEAR_APERTURE_UNSUPPORTED` | 异形、带孔或偏心的通光孔径 |
| `SURFACE_NOT_TRANSMITTING` | 反射面（曼金镜） |
| `MATERIAL_UNSUPPORTED` | 梯度折射率或双折射介质 |
| `OWN_EDGE_UNSUPPORTED`、`EDGE_SHAPE_UNSUPPORTED` | 旋转对称曲面上的矩形自身边缘、柱面上的圆形自身边缘 |
| `FIELD_UNSUPPORTED` | 本工具包不认识的曲面或元件字段（来自更新的 Engine）：它可能改变零件 |
| `GLASS_BODY_INVALID`、`SURFACES_INTERSECT`、`PROFILE_UNDEFINED_INSIDE_OUTLINE` | 不是有效实体的玻璃体 |
| `SURFACE_APPROXIMATION_EXCEEDS_LIMIT` | STEP 的 B 样条无法在 `--max-deviation` 内表示的非球面 |
| `STEP_CHECK_FAILED` | 回读结果与 Project 不一致的 STEP 文件（不应出现；请报告） |

STEP 文件正确、但图纸无法生成的元件为 `INCOMPLETE`：只写出其已核对的 STEP 文件，`missing_files` 列出缺少的 PDF 和
DXF。STEP 文件不含公差，因此无论规格内容如何，它都不是该零件的生产发布：

| 问题 | 图纸 |
| --- | --- |
| `DRAWING_DOES_NOT_FIT` | 文字（过长的注释或数值）无法在一张 A3 图纸上清晰排版；`details.layout` 列出放不下的内容 |
| `DIMENSION_NOT_EXACT` | 名义值不是模型精确值的带公差标注（不应出现；请报告） |

### 衍射面，以及文件未包含的内容

带衍射结构的透镜按“基面加结构数据”导出。图纸为每个衍射面列出一张表，使用 Project 的精确数值：归一化半径、以弧度表示的
相位系数、级次、浮雕深度或设计波长、闪耀级次和台阶数。`export.json` 的 `geometry.surfaces[].diffractive` 中有相同内容。
STEP 实体、截面视图和尺寸只表示基面；STEP 文件头和图纸注释都注明这一点，摘要中列出 `not_in_solid: ["S2.diffractive"]`。
Project 没有说明浮雕刻在曲面的哪一侧，需要与加工厂商定。生产图纸还需要规格中的 `diffractive_tolerance`，以及 Project 中
给出的浮雕：只有相位或只有 `ideal_efficiency` 时，得到的是报价草图。这些文件只传递设计所给出的内容，不表明加工厂能够制造
该结构。

Project 对该透镜给出、但这些文件没有包含的其他内容，列在 `export.json` 中该元件的 `omitted` 里。其中五项可能关系到零件
如何制造，还会写入图纸注释和摘要的 `omitted`：曲面的 `surface_quality`、`scatter`、材料的 `model_glass`、模型自带的外形体（`design_geometry`，仅重复镜片自身外形时除外）
和 `power_ratings`。

其他命令读取同一个基面。`dfx check` 测量基面，并在 `notices` 中注明：不检查环带、台阶和浮雕深度。`export manufacturing`
按曲面列出该结构（CSV 中为末尾的附加列），并在损失日志中记一条 `DIFFRACTIVE_BASE_SURFACE`。`export compare` 逐项比较
相位、级次和浮雕。

### 制造规格

Project 给出名义几何、玻璃、通光孔径和膜层的光学性能。CAD 会列明未导出的材料来源和表面质量。
模型玻璃描述色散，无法确定可采购的玻璃牌号。请在图纸规格中写明牌号、所需的表面疵病和粗糙度要求，
以及公差、面形、倒角和零件号。通过 `--spec` 提供这些信息，文件格式为 JSON。

```json
{
  "schema": "os-optics-kit.lens-spec",
  "schema_version": 1,
  "defaults": {
    "revision": "A",
    "centre_thickness_tolerance": 0.05,
    "outline_tolerance": {"plus": 0, "minus": 0.05},
    "centering": "4/ 3'",
    "material": {"stress_birefringence": "0/ 20", "bubbles": "1/ 3×0.16", "inhomogeneity": "2/ 1;1"},
    "surfaces": {"*": {"form": "3/ 3(1)", "imperfections": "5/ 3×0.16", "radius_tolerance": {"percent": 0.2},
                       "chamfer": {"width_mm": 0.3, "angle_deg": 45, "width_tolerance_mm": 0.1}}}
  },
  "parts": {
    "L1": {"part_number": "OSK-1001", "title": "Biconvex lens f 50", "material": {"designation": "N-BK7 (SCHOTT)"},
           "surfaces": {"S1": {"coating": "AR 400-700 nm, Ravg < 0.5%"}, "S2": {"coating": "AR 400-700 nm, Ravg < 0.5%"}}},
    "D1:G1": {"part_number": "OSK-1002-1", "centre_thickness_tolerance": {"plus": 0.1, "minus": 0.02}}
  }
}
```

`parts` 以精确的元件 ID 为键（每项一片玻璃）；`defaults` 适用于每个零件，`surfaces: {"*": ...}` 适用于每个曲面
（`"*"` 中的半径公差跳过平面，`"*"` 中的膜层跳过胶合面）。零件自身的值优先于其 `"*"`，再优先于 `defaults`；
`null` 表示“未规定”，并屏蔽默认值。

| 字段 | 含义 |
| --- | --- |
| `part_id`（仅用于 `parts`） | 该条目[所针对的透镜](#条目所针对的透镜) |
| `part_number`、`revision`、`title` | 标题栏；零件号也用作文件名（默认：元件 ID，其中 `/` 和 `:` 换成 `-`） |
| `material` | 牌号文本，或 `{designation, stress_birefringence (0/), bubbles (1/), inhomogeneity (2/)}` |
| `outline_tolerance`、`centre_thickness_tolerance` | 一个数（± mm）或 `{"plus": , "minus": }`（mm）；矩形的公差适用于两个宽度 |
| `centering` | ISO 10110-6 的 `4/` 文本 |
| `surfaces.S1` ……、`surfaces.front`、`surfaces.back` | 每个曲面，用 Project 的曲面 ID 或按面指定（`front`：元件模型的第一个面，除非元件反向安装，光先到达该面；`back`：另一面；同一个曲面只能用一个键）：`radius_tolerance`（`{"mm"}`、`{"plus","minus"}` 或 `{"percent"}`）、`form`（`3/`）、`imperfections`（`5/`）、`laser_damage`（`6/`）、`coating`、`chamfer`（`{"width_mm","angle_deg","width_tolerance_mm"}` 或 `"none"`）、`roughness`、`diffractive_tolerance`（文本，如 `depth ±5 %, zone radii ±2 µm`，仅用于衍射面） |
| `notes` | 打印在注释中的文本 |

ISO 文本按原样保留，且必须以其代号开头（`3/`、`4/`……）。文本只能使用图纸能打印的字符：Windows-1252、希腊字母
和 Symbol 字体的符号（`Ø ± ° × µ λ ≤ ≥` 都可以）。未知字段、类型错误、负公差、使零件下极限为零或负值的公差
（`5 ±6`、`R 50 ±60`）或零件没有的曲面会使请求被拒绝（`SPEC_INVALID`，并指出字段）；不对应任何透镜元件
或指向整个胶合组的键为 `SPEC_PART_UNKNOWN`。

生产图纸需要：外形和中心厚度公差、`4/` 定心，以及每个曲面的 `3/` 面形、`5/` 表面疵病、曲面的半径公差，和 Project
镀膜的曲面上的膜层，以及衍射结构的浮雕和公差。其他内容在规定时打印，未规定时打印为 `-`；不隐含任何一般公差。缺少必需值的零件是**报价草图**：
状态为 `QUOTATION_DRAFT`，图纸带水印、标题栏状态 `QUOTATION DRAFT - NOT FOR PRODUCTION` 和列出缺失字段的
“Missing production data”框，`export.json` 中的 `specification.missing` 列出这些字段。不给 `--spec` 时每个零件都
是草图，这正是索取初步报价的方式。

### 条目所针对的透镜

`parts` 的键是元件 ID；设计修改之后，同一个 ID 可能指向另一片透镜。写明每个条目所针对的[零件 ID](#写出的内容)，工具包就能发现这种情况：

```json
"parts": {"L1": {"part_id": "P-1A2B3C4D5E", "centre_thickness_tolerance": 0.05}}
```

零件 ID 由 `cad spec` 写入。不带 `--from` 时，它新建一份规格文件，每片透镜一个条目。带 `--from` 时，它读取已有的规格文件或
`dfx check` 的要求文件，把每个条目放到它所针对的透镜上：

```bash
os-optics-kit cad spec design.json --out spec.json
os-optics-kit cad spec edited.json --from spec.json --out spec-new.json
```

它会列出对每个条目的处理：`KEPT`（保留）、`MOVED`（移动）、`RECORDED`（条目没有写零件 ID，视为针对现在使用该 ID 的透镜）、
`ADDED`（为没有条目的透镜新增）。另有两种需要人工处理，此时状态为 `INCOMPLETE`（退出码 2）：`CHECK` 表示透镜本身已改变，
`LEFT_OUT` 表示该条目的透镜已不在设计中。如果 `MOVED` 的条目写明了曲面，而它的玻璃在胶合透镜中的位置改变了或已从中拆出，也需要人工核对并给出
`INCOMPLETE`：此时 S2 可能是另一个面。`--from` 给出的文件不会被修改。

位于其透镜上的条目，其曲面会改为按面命名：`D1:G2` 的 `S3` 变成 `back`（记录中的 `renamed`）。在胶合透镜中增加或去掉一层时，
面的位置不变，所以写明 `back` 的条目在下一次 `cad spec --from` 之后仍把数值留在这个面上。仍以曲面 ID 命名曲面、并移到胶合透镜中
另一位置的条目，如上所述交给人工处理。`dfx check` 的要求文件同样接受 `front` 和 `back`。

| 命令 | 条目所写的零件 ID 与透镜不符时 |
| --- | --- |
| `cad export` | 涉及所选透镜时拒绝（`SPEC_PART_MISMATCH`，退出码 4，不写出任何文件） |
| `export manufacturing` | 同样拒绝，规格文件和要求文件都检查 |
| `dfx check` | 照常写出报告并给出提示；该条目仍按其元件 ID 使用 |

消息会说明条目针对哪片透镜、该透镜现在在哪里，以及下一步怎么做。透镜移动了，就运行 `cad spec --from`；透镜本身改变了，就先核对
该条目的数值是否仍然适用，再把 `part_id` 改为新的 ID。`part_id` 是可选的，没有它的条目仅按元件 ID 使用。

### ISO 10110 文本

`cad export` 和 `export manufacturing` 会读取每条代号文本，并以固定单位写出其含义。原文始终按原样保留。

| 文本 | 读作 |
| --- | --- |
| `0/20` | 应力双折射，20 nm/cm |
| `1/3×0.16` | 3 个尺寸为 0.16 mm（面积的平方根）的气泡或杂质，总面积 0.0768 mm² |
| `2/3;2` | 均匀性等级 3（折射率变化峰谷值 4 × 1e-6）和条纹等级 2（面积的 5 %）；短横表示未规定 |
| `3/2(0.5)` | [面形](dfx.md#iso-10110-面形标注)，以表面高度的 nm 表示，并注明所用波长 |
| `4/2'`、`4/1'30"(0.05) A` | 表面倾斜（arcsec）、横向偏移（mm）、基准字母 |
| `5/3×0.16; C3×0.16; L3×0.008; E0.1` | 表面疵病、膜层疵病、长划痕（宽度）、边缘崩口；`5/T3` 是可见度等级 |
| `6/10 J/cm²; 1064 nm; 10 ns` | 激光损伤阈值（J/cm²、W/cm² 或 W/cm）、波长、脉冲宽度 |

`00/`、`01/` 和 `02/` 规定的是原材料，而不是成品零件。小数点和小数逗号都能读取。

含义不清的文本不会被猜测，例如没有单位的角度（`4/ 2`）、scratch-dig 数对（`5/ 60-40`）、缺少脉冲宽度的 `6/`。这类文本
仍按原样绘制和导出：`cad export` 把它列在 `indications_not_read` 中并说明原因，`export manufacturing` 在损失日志中记为
`INDICATION_NOT_READ`。

以上读法依据公开的样页：`0/` 至 `2/` 用第 [18](https://cdn.standards.iteh.ai/samples/68155/30bd5f782685492f82089763b9b86b54/ISO-10110-18-2018.pdf) 部分（2018），条纹等级用第 [4](https://cdn.standards.iteh.ai/samples/21004/5234d96a447a486fb597b13358fd7880/ISO-10110-4-1997.pdf) 部分（1997），另有第 7 部分
（[1996](https://cdn.standards.iteh.ai/samples/18093/c489cc899beb427996278c46c8e35277/ISO-10110-7-1996.pdf)、[2008](https://cdn.standards.iteh.ai/samples/42012/9e65d01af353448880b83b068902f2aa/ISO-10110-7-2008.pdf)）和第 [17](https://cdn.standards.iteh.ai/samples/30924/05627acfbe6e4ba3968fae9e6f6910ab/ISO-10110-17-2004.pdf) 部分（2004）。`4/` 的写法来自[亚利桑那大学的课程讲义](https://wp.optics.arizona.edu/visualopticslab/wp-content/uploads/sites/52/2016/08/Section5Slides.pdf)。未读第 6、7
部分的较新版本和较新的条纹等级。文本能够读取，并不表示零件或图纸符合该标准。

### 写出的内容

每个零件都有一个**零件 ID**（Part ID），例如 `P-E681D9B5F9`。它由名义零件本身生成：玻璃、厚度、外形、曲面及其
衍射结构，以及膜层。玻璃按其 ID 和折射率数据计入，因此 Project 中名称相同但数据不同的两种玻璃会得到不同的零件 ID。膜层按其 ID
和性能记录计入：类型、R / T 波段、光谱或角分辨表、相位、群延迟上限和入射角范围。数字的写法（`1.50` 或 `1.5`）没有影响；
玻璃的名称、有效波段、吸收和热学数据，以及膜层的名称、依据和数值状态不计入。零件 ID 在
`export.json`、图纸、STEP 产品的描述和 `export manufacturing` 的表中相同。重新编号元件时它不变；零件改变后 ID 随之改变，
相同的零件共用一个 ID。在折射率数据、衍射结构和膜层记录计入之前，由工具包开发版本写出的文件对同一零件给出的是另一个 ID：比较之前请重新导出，
带零件 ID 的规格文件请运行 `cad spec --from`。

- `<零件号>.step`：以毫米为单位的名义实体，位于零件坐标系（+Z 沿元件模型轴从 S1 指向末面，S1 顶点在原点；Project 可能将其反向安装），产品名为零件号，材料为
  该玻璃。平面、球面、圆柱面、纯二次曲面（以旋转或扫掠的精确圆锥曲线表示）和锥面是精确的；非球面是与精确矢高相差
  不超过 `--max-deviation`（默认 0.0001 mm）的 B 样条，在 `geometry.approximations` 中给出所测得的最大偏差。曲面在
  外形之内的自身边缘到外缘之间是平环，与引擎的建模一致。实体中不含倒角（倒角在图纸上）。每个文件在保留前都会回读：
  一个有效的封闭实体，其中心厚度、外形、体积和曲面与 Project 比对（`geometry.step_check`）。
- `<零件号>.pdf` 和 `.dxf`：同一张按 ISO 比例绘制的 A3 图纸：截面（XZ，柱面或矩形零件另加 YZ），带光轴和剖面线；外形
  直径或宽度和中心厚度及其公差，各通光孔径 `Øe`，作为参考尺寸的自身边缘直径和边缘厚度，半径标注（`R 50 ±0.2% CX`），
  倒角标注；ISO 10110 表（左曲面、材料、右曲面），每个非球面一张 ISO 10110-12 表，每个衍射结构一张表，注释和标题栏（零件号、元件、材料、
  零件 ID、比例、单位、状态、Project 及其 SHA-256、版本）。Project 给出的每个尺寸都打印其精确值，从不舍入：中心厚度、外形直径
  或宽度（恰为给定半宽的两倍）、半径、通光孔径和自身边缘。因此带公差尺寸的极限就是围绕 STEP 实体名义值的规定极限：
  5.000049 mm 厚、公差 `±0.00001` 打印为 `5.000049 ±0.00001`，绝不会是 `5 ±0.00001`。只有计算得到的参考尺寸边缘厚度
  四舍五入到 4 位小数。名义值不是模型精确值的带公差标注不会被绘出（`DIMENSION_NOT_EXACT`）。
  表格单元格中的公差在其 `/` 之后换行，绝不在数字中间断开；含较长数字的列会加宽。比例取整张图纸仍清晰可读的
  最大比例。文字无法清晰排版的图纸为 `DRAWING_DOES_NOT_FIT`，其
  `details.layout` 列出放不下的内容：互相重叠的文字、比所在表格单元格更宽的数字，或视图所需尺寸与图纸空闲区域的对比。
  DXF 中零件在模型空间按真实尺寸绘制，带有测量该几何的真正 DIMENSION 实体。每个实体都带有与 PDF 相同的文字，并放在
  PDF 上的同一位置，因此重新生成尺寸的 CAD 程序无法舍入其名义值。精度和公差记录为覆盖值，零件周围的图纸按绘图比例
  缩放。
- `export.json`：每个元件的 `status`、`files`（文件名、SHA-256、大小）、`missing_files`、`geometry`、`drawing.callouts`（特征、文本、
  数值、模型的精确 `nominal`（计算得到的边缘厚度为 null）、公差及其给出的 `limits_mm`）、`specification`（缺失字段、
  每个值的来源和每条 ISO 10110 文本的含义）、`omitted` 和 `problems`。

| 状态 | 退出码 |
| --- | --- |
| `EXPORTED`：每个选中元件都按生产图导出 | 0 |
| `QUOTATION_DRAFT`：全部导出，部分为草图 | 2 |
| `INCOMPLETE`：部分元件为 `UNSUPPORTED`，或缺少图纸（`INCOMPLETE`） | 2 |
| `NOTHING_EXPORTED`：没有元件能够导出 | 2 |
| 被拒绝（未知 ID、无效规格、`SPEC_PART_MISMATCH`、两个零件同名文件的 `PART_FILE_CONFLICT`、`OUTPUT_EXISTS`） | 4 |

相同的 Project 和规格得到逐字节相同的文件。`--overwrite` 替换 `--out` 中先前导出的 `.step`、`.pdf`、`.dxf` 和
`export.json`，从不替换输入。

### 整个系统的一张表

`cad export` 一次画一个零件。要得到同轴系统中所有透镜的参数表，使用同一份规格文件（以及 `dfx check` 的要求文件）：

```bash
os-optics-kit export manufacturing design.json --out table --spec spec.json --requirements requirements.json
```

它写出 `manufacturing.json`、`manufacturing.csv` 和 `manufacturing.md`：每个玻璃元件一行，包含 Engine 面表的数值（半径、
中心厚度、通光与机械直径、玻璃、n_d、V_d）、零件的边缘厚度和矢高（倒角前），以及规格文件中的公差和 [ISO 10110 文本](#iso-10110-文本)：
原文以及换算成固定单位的数值（JSON 中的 `reading`，CSV 中的 `*_converted` 列）。以条纹间隔表示的面形会注明换算所用的波长；要求文件在面形文本旁写明的检测直径也一并列出。要求
文件中的倒角会替换规格文件的倒角。每个字段都注明来源；没有任何输入给出的字段在 `loss-log.json` 中记为 `SPEC_FIELD_MISSING`。只有当玻璃声明的有效波段（真空波长）包含
d 线时才写出 n_d，包含 d、F、C 三条线时才写出 V_d：超出波段外推得到的数值不写出，其损失日志条目写明该波段和不在其中的
谱线。常数折射率玻璃（`CONSTANT_INDEX`，例如没有任何目录给出名称的导入玻璃）没有 V_d。折返、偏心或光轴不沿 +Z 的系统
只写出损失日志并以退出码 1 结束（`NON_COAXIAL_POSE`）；含反射镜的系统（`REFLECTION_UNSUPPORTED`，Engine 的面表只包含透射面）和
[镜头记录](lens-starts.md)（一个复合单元，`COMPOUND_UNSUPPORTED`）同样如此：离轴系统和镜头记录中的元件可用 `cad export` 绘制。各行以组件实例 ID（`L1`、`L2:G1`）为键，重新编号组件的编辑会改变它，零件 ID 则不变。加 `--xlsx` 会把这些表和
损失日志另存为 `manufacturing.xlsx`。加 `--pdf` 会把 `manufacturing.md` 排版在 A4 横向页面上，写为 `manufacturing.pdf`。
它需要 matplotlib（`pip install "os-optics-kit[plot]"`，在写出任何文件之前检查）。所有文字使用同一种等宽字体：每列宽度等于其最长的
单元格，过长则换行；跨页的表格重复表头。列数多到一页放不下的表格分成几部分打印，每部分都带第一列和一行说明其列号；
高于一页的段落或表格行续排到下一页。字体中没有的字符（例如中文名称）打印为 `?`，并在损失日志中记为 `PDF_CHARACTER_REPLACED`。

加上 `--tolerance STUDY_DIR`（以及可选的 `--sensitivity STUDY_DIR`）后，每个元件还会列出已完成的
[公差研究](studies.md#公差报告)中扰动它的参数：采样的偏移范围、对每个目标的贡献，以及在预算中的占比。同样的行写在
`manufacturing-tolerances.csv` 中。研究中保持标称值的字段列为未模拟；不属于任何元件的参数单独列出并注明原因。这些是模拟
过的偏移量，不是图纸公差：图纸公差仍要在规格文件中给出，在此之前显示为缺失。

### 玻璃导出为 AGF 目录

```bash
os-optics-kit export agf design.json --out glasses
```

把 Project 声明的、AGF 格式能精确表达其折射率的每种玻璃写为 `glasses.agf`：Schott 幂级数（公式 1）、最多三项的 Sellmeier 公式
（公式 2）或 Herzberger 公式（公式 3），以空气波长表示、相对于 20 °C、101325 Pa 的空气，与从目录复制的玻璃相同。每条记录写出
Project 自己的系数、波段（`LD`）、Schott dn/dT（`TD`）和内透射率行（`IT`）。Engine 能读取 AGF 文件但不写出，因此由工具包写出文件，
再用 Engine 的读取器回读；回读结果不同的玻璃会使文件不被写出。`loss-log.json` 列出每种玻璃的 AGF 名称和公式：

| 条目 | 含义 |
| --- | --- |
| `AGF_INDEX_CONVENTION`（拒绝） | 公式以真空波长或绝对折射率表示（没有 `index_reference` 的玻璃），或相对于其他条件的空气：同样的系数会给出另一个折射率，且不重新拟合 |
| `AGF_LAW_UNREPRESENTABLE`（拒绝） | 常数折射率、数据表、温度 Sellmeier 公式、多于三项的 Sellmeier 公式，或指数不同的幂级数 |
| `AGF_MEDIUM_UNREPRESENTABLE`（拒绝） | 晶体或梯度折射率 |
| `AGF_BAND_ROUNDED` | 玻璃的波段窄于其公式的来源波段：`LD` 写出向内舍入到 1e-6 µm 的波段 |
| `AGF_TD_REFERENCE_AIR` | dn/dT 的参考温度不是 20 °C：AGF 读取器把 `CD` 视为相对于 `TD` 参考温度下空气的折射率，而公式相对于 20 °C 的空气，因此读出的折射率相差空气折射率的变化（5 °C 约为几个 1e-6）；系数不重新拟合 |
| `AGF_FIELD_NOT_WRITTEN` | 标量或消光系数损耗、散射，或 dn/dT 适用的温度范围，AGF 不表达这些 |
| `AGF_ED_NOT_STATED` | Project 没有给出热膨胀、密度或部分色散：`ED 0 0 0 0 1`，忽略热膨胀 |

被拒绝的玻璃不写入，命令以退出码 1 结束；一种玻璃都没有写出时，只写出损失日志。`NM` 行上的 n_d 和 V_d 是公式在 d、F、C 空气
谱线上的值。文件为 ASCII，行尾为 CRLF。没有安装任何镜头设计程序，也不声称它们能打开该文件。

## 与光学处方核对

厂商的 CAD 模型和光学处方是两份独立的文件，可能互相矛盾。在做设计决定之前，把两者都导入并比较：

```bash
os-optics-kit import-prescription lens.zmx --out lens-zmx.json
os-optics-kit cad import lens.step --material N-BK7 --out lens-cad.json
os-optics-kit export compare lens-zmx.json lens-cad.json --lens L1 --tolerance-mm 0.01 --out check
```

`export compare` 列出差异超过容差的每个曲率半径、厚度和直径；玻璃折射率不同时也会列出。两个 Project 的近轴焦点显示这一
差异对设计的影响。

## 核对导出的文件

一种文件格式可能保留了所有曲率半径和厚度，却丢失了边缘定义：原本是平边的地方，曲面会继续延伸，玻璃的最小厚度随之改变，
而光学结果不变。交付文件之前，或在其他程序保存过它之后，请重新读取并核对：

```bash
os-optics-kit export zmx design.json --out handoff
os-optics-kit export compare design.json handoff/system.zmx --out handoff-check
```

`handoff-check/comparison.md` 列出差异。每个面：面形、通光直径、曲面终止处的直径和机械直径，以及衍射结构的
相位、级次和浮雕；面与面之间：中心厚度或空气间隔、玻璃的最小厚度和边缘厚度、最小空气间隙；此外还有玻璃、镀膜、顺序和系统数据。只有一侧给出的量列为未比较。相交的面
即使两侧一致也会列出；面表不包含的内容（例如目标、探测器数据和机械件）同样会列出。退出码 0 为
`MATCH`，1 为 `DIFFERENT`（折返或偏心系统为 `REFUSED`：请改为对两个 Project 分别运行
[`dfx geometry`](dfx.md#壁厚与空气间隙)），2 为 `INCOMPLETE`：没有差异，但有的量无法比较。对只含一个透镜的
STEP 文件，先用 `cad import` 导入，再用 `--lens ID` 比较得到的 Project。两侧都由同一个引擎读取，因此结果不能说明其他程序
如何读取该文件。

## 限制

- 精确光学面：平面、球面、柱面（柱面镜）、锥面（锥透镜），以及圆环面：当一条经过圆环中心、垂直于其轴并由另一个面
  确定的直线穿过该面时，写成引擎的环面（环面透镜和环面反射镜）。在自身旋转轴上被穿过的圆环面（该点是尖点而非顶点）
  会被拒绝，加 `--fit-aspheres` 也一样；自由曲面除非拟合，否则拒绝。棱镜按其精确平面追迹。
- 外形：以光轴为中心的圆或矩形。柱面镜的外形取自沿光线方向看到的实体轮廓，与侧面以何种曲面存储无关：以 B 样条面
  导出的圆形边缘仍是圆形。其倒角或圆角的矩形按矩形建模（`OUTLINE_APPROXIMATED`，并说明矩形超出玻璃多少），略偏离光轴的
  圆形边缘按包住它的居中圆建模（`OUTLINE_NOT_CENTRED`）；该说明给出玻璃凸轮廓以外的外形面积比例（`share`，该说明中始终给出；
  仅偏离光轴的矩形得到不带比例的 `OUTLINE_NOT_CENTRED` 说明）。D 形切边、多边形和偏离光轴的零件、偏离光轴超过其边缘到光轴
  最大距离 1% 或居中圆未覆盖面积超过 2% 的边缘、光学面上有通孔或槽的零件、玻璃内部的封闭空腔以及胶合面上的气穴会被拒绝；
  较小的缺口、凹口以及其他透镜的四角倒角给出警告 `OUTLINE_PAST_PART`。透镜外侧光学面上的盲凹坑或台阶不会被拒绝：模型把该
  曲面延续过去，并给出警告 `SURFACE_PAST_FACE` 及其比例（光轴上的大凹坑甚至可能被当作该光学面）；使用结果前请检查该警告。胶合组的每个元件单独检查，因此直径相差约 1% 以上的元件
  会被拒绝。当某个光学面（平凸透镜的平面）覆盖法兰时，法兰上的平边计入限值。比例在横跨外形 64 条线的网格上测量（细长条的
  短边方向线更少）：小于一个单元的孔或缺口可能检测不到，许多与网格对齐的此类细节累积起来也可能检测不到，接近 2% 限值的
  缺口误差约为半个百分点。
- 锥透镜没有近轴焦点：探测平面位于其后 50 mm；引擎把锥面之后的高斯光束报告为 `OUT_OF_MODEL_SCOPE`（光线和功率
  仍会追迹）。
- 胶合透镜：不建模胶层（在模型的近似项中说明）。
- 机械件的每个面都吸收：没有散射，也没有金属的镜面反射。
- 开放壳体（没有内部的曲面模型）既不是光学元件也不是不透明实体：不导入（`OPEN_SHELL`）。请在 CAD 软件中把它封闭
  后导出为实体。
- 反射镜是其镀膜面上的理想反射器；不追迹穿过基底的光。
- 装在镜架中的透镜与镜架接触。os-optics 0.15.0 把机械件按其小面的包围盒检查，会拒绝这样的 Project；此时套件
  以 `ENGINE_FACET_BODIES_REQUIRED` 拒绝，而不是写出引擎会拒绝的 Project。可以把透镜和镜架分开导入
  （`--body B2=ignore`），或使用能精确检查小面实体的 os-optics 版本。该版本也能追迹穿过平面上孔洞的光束；
  在 0.15.0 中，落在带孔平面上的光束可能以 `OUT_OF_MODEL` 结束。在该版本中，透镜与镜架的距离在镜架小面的弦高偏差
  之内时，报告 `OPTICAL_BODIES_CONTACT_UNDETERMINED`（`warnings` 和报告的 `check` 中的警告）：小面无法区分
  贴合与微小的重叠或间隙。减小 `--deflection` 可以缩小这一范围。
