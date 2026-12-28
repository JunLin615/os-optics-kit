# DFX 筛查

[os-optics-kit](../../README.zh-CN.md) · [English](../en/dfx.md) · 简体中文

`os-optics-kit dfx` 对 Project 做可制造性（DFM）、可装配性（DFA）和可测试性（DFT）筛查。它把设计的实测事实（透镜
元件的各项厚度、曲面的斜率和非球面偏离量、光学实体之间的重叠、装配计划中的发现项、能测到某个曲面的面形检测方法）
与能力档案（capability profile）中的限值行逐一比较，每条规则、每个对象写一行：实测值、所用限值、其策略和出处。

筛查需要显式启用，不修改输入。内置档案收录的是公开的典型能力和明示的
假设，因此报告只用于对照明示限值筛查。价格、报价、交期、供应商承诺和实际生产良率都不在范围内。

## 安装与入口

`python -m pip install os-optics-kit` 安装此命令。`dfx check`、`dfx geometry` 与 `dfx pose` 需要引擎 `os-optics`（随套件安装）；
`dfx --help`、`dfx metrics`、`dfx rules ...` 和 `dfx profile ...` 不会导入引擎。

```text
os-optics-kit dfx check SOURCE [--family dfm,dfa,dft|all] [--rule ID] [--skip ID] [--lens ID]
                            [--plan PLAN_DIR] [--requirements REQ.json] [--spec SPEC.json]
                            [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
                            [--out DIR] [--overwrite] [--fail-on none|warning|unknown|fail]
os-optics-kit dfx geometry PROJECT [--configuration ID] [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
os-optics-kit dfx pose PROJECT.json --identity | --assembly A.json --focus-mm F [--profile NAME|FILE|DIR]
os-optics-kit dfx rules list [--family F] | rules show RULE_ID | rules validate PACK.json|DIR
os-optics-kit dfx profile validate NAME|FILE|DIR [--base NAME|FILE]
os-optics-kit dfx profile show [--format json|md] [--out FILE]
os-optics-kit dfx profile tolerance SPEC.json --mapping MAPPING.json --out STUDY.json
os-optics-kit dfx profile export --out DIR | profile import DIR --out PROFILE.json
os-optics-kit dfx metrics
```

```bash
os-optics-kit dfx --help
os-optics-kit dfx metrics
os-optics-kit dfx rules list --family dft
os-optics-kit dfx rules show DFT.FORM_TUR.MIN
```

`metrics` 列出每个指标的单位、定义、约定以及限值可用来划定范围的上下文属性；`rules list` 列出每条规则的指标、
比较符、限值行数和策略；`rules show` 给出一条规则的指标定义、限值行和出处。

## 检查设计

`SOURCE` 可以是：

- Project JSON；
- 已保存的运行目录：单独给出时检查该运行的 Project；加 `--project P.json` 时检查 `P.json`，并记录该运行相对于它
  的新鲜度（`inputs.run.freshness`）。只有以运行目录为来源，才有[膜层上的入射角](#膜层上的入射角)；
- 装配计划目录（`os-optics assembly plan`）：检查其最新修订版的 Project，或用 `--plan-revision N` 指定；此时 DFA
  族使用该计划。

| 选项 | 含义 |
| --- | --- |
| `--family dfm,dfa,dft\|all` | 要检查的族，可单选或组合（默认 all）；可重复或用逗号分隔 |
| `--rule ID`、`--skip ID` | 只检查这些规则，或排除这些规则 |
| `--lens ID` | 只检查这些玻璃元件（`L1`、`UNIT/L4`、`D1:G2`）；默认检查 Project 中的所有透镜 |
| `--plan PLAN_DIR` | 本 Project 的装配计划，供 DFA 使用（`--plan-revision N`，默认最新修订版） |
| `--requirements REQ.json` | 按零件和曲面给出的公差（见[要求文件](#要求文件)） |
| `--spec SPEC.json` | `cad export` 的透镜规格：使用其中的数值公差、倒角和 `3/` [面形标注](#iso-10110-面形标注)，其他 ISO 10110 代码文本[换算成固定单位](#透镜规格中的其他文本)列出 |
| `--profile NAME\|FILE\|DIR` | 基础档案：`public-screening`（默认）、档案 JSON 或表格目录 |
| `--overlay FILE\|DIR` | 叠加在基础档案上的覆盖档案；可重复，后给出的优先（`--rules PACK.json` 与之相同） |
| `--process ID` | 对每个测量强制使用一个已声明的工艺（默认按曲面形状选择） |
| `--out DIR` | 报告目录（默认 `./dfx`），须为新目录或空目录；`--overwrite` 替换先前的报告 |
| `--fail-on none\|warning\|unknown\|fail` | 所选族的最差状态达到该级别时以 1 退出（默认 `none`；`error` 等同 `fail`） |

`--configuration ID` 在有多个配置的 Project 中选择一个配置；`--catalog FILE` 指定目录零件所用的公开光学目录（默认
本地目录存储）；`--select family:F|rule:ID` 是另一种选择方式。

```bash
os-optics project run docs/examples/dfx/project.json --out-dir run
os-optics-kit dfx check run --project docs/examples/dfx/project.json --family dfm --out dfx-run
os-optics-kit dfx check docs/examples/dfx/project.json --family dfm --out dfx-gate --fail-on warning \
  --skip FAB.INFLECTION.MAX --skip FAB.AOI.MAX --skip FAB.AOI.RANGE --skip FAB.CA.MOUNT.MIN
```

单独一个 Project 既没有追迹光线，也没有镜座，需要这些数据的规则为 `NOT_EVALUATED`，`--fail-on warning` 和 `unknown`
都会把它计入。请提供数据（已保存的运行、镜座开口），或者像上面那样跳过这些规则。

## 阅读报告

无论结果如何，`dfx.json`、`dfx.md` 和 `dfx.csv` 都会写入 `--out`。标准输出是一份紧凑的 JSON 摘要（`worst_status`、
`counts`、`families`、`profile`、`gate`）。
`dfx.csv` 每行的最后一列 `notice` 包含配置文件的声明和适用的公开数据筛查提示。单独复制一行到电子表格时，也能看到筛查的适用范围。
带衍射结构的透镜按其基面测量：提示中会指出该曲面，没有任何一行检查其环带、台阶或浮雕深度。

- `summary.status`：所选各族中最差的状态；`summary.by_family`：每个族的状态和计数。
- `rows[]`：`rule_id`、`family`、`subject.id`（`L1`、`L1/S2`、`L1/S2@CLEAR`、`L1+L2`、`plan:r0002/mnt-1`）、
  `metric`（`value`、`state`、`unit`、`location`，区间值的 `lower`/`upper`）、`limit`（`limit_id`、`value`、
  `comparator`、`scope`、`policy`、`basis`、`source_refs`、`assumption`）、`outcome`、`status`、`reason`、
  `message`、`details`。
- `coverage`：每条规则的 `state`（`EVALUATED`、`FAMILY_NOT_SELECTED`、`NOT_SELECTED`、`SKIPPED`、
  `DISABLED_BY_PROFILE`、`NO_MEASUREMENTS`）和 `disabled_subjects`；以及 `metrics_without_rules`。
- `spec_texts`：[透镜规格中的其他文本](#透镜规格中的其他文本)及其含义。
- `profile`（各层及其哈希和合并后的摘要）、`inputs`（各输入及其 SHA-256）、`sources`、`notices`。

| 结论（outcome） | 状态（status） | 何时出现 |
| --- | --- | --- |
| `PASS` | `PASS` | 测量值满足限值 |
| `ADVISORY` | `WARNING` | 不满足，策略为 `ADVISORY` |
| `MANUAL_REVIEW` | `UNKNOWN` | 不满足，策略为 `MANUAL`：由人来决定 |
| `FAIL` | `FAIL` | 不满足，策略为 `HARD` |
| `NOT_EVALUATED` | `UNKNOWN`（几何超出模型时为 `OUT_OF_MODEL_SCOPE`） | 未作判定，`reason` 说明原因：缺数据（`NO_SAVED_RUN`、`NO_MOUNT_STATED`、`NO_QUALIFIED_UNCERTAINTY`、`UNCERTAINTY_NOT_APPLICABLE`、`UNCERTAINTY_APPLICABILITY_UNKNOWN`、`UNCERTAINTY_UNBOUND`、`NO_ASSEMBLY_PLAN`、`UNINTERPRETED_DECLARATION`）、范围内没有限值（`NO_LIMIT_IN_SCOPE`、`SCOPE_ATTRIBUTE_UNKNOWN`）、超出模型、边界未定（`BOUNDARY_UNRESOLVED`） |
| `NOT_APPLICABLE` | `NOT_APPLICABLE` | 规则与该对象无关（非球面规则用于球面、未提出要求） |

缺失的东西绝不会报告为 `PASS`。区间值只有当区间内每个值都满足限值时才算通过。限值行为 `DISABLED` 的对象不产生行，
由该规则的覆盖记录列出。未选中的族只出现在覆盖记录中，所选族的各行与它无关。

退出码：只要写出报告就是 0；只有通过 `--fail-on` 才是 1；4 表示请求被拒绝（未知的族、规则或工艺，无效的档案或
要求文件，`OUTPUT_EXISTS`），标准错误输出 `{"error": {...}}`，不写任何文件。

## 测量内容

### DFM：透镜元件与曲面

每个玻璃元件：中心厚度、边缘厚度（在外形边缘处）、毛坯边缘厚度（外形半径 + 0.5 mm，即最终磨边前直径大 1 mm 的
毛坯）、任意位置的最小厚度、外形直径与中心厚度之比。每个曲面：通光口径
余量、通光直径与实体直径之比。每个曲面在两个域上——`CLEAR`（通光口径）和 `MACHINED`（到曲面自身边缘，否则到
外形边缘）——计算：最大斜角、最小凹面局部半径、顶点半径与域直径之比、最大非球面偏离量及其斜率、拐点数。写明
[抛光越程](#倒角与抛光越程)时增加 `OVERRUN` 域。
`--requirements` 或 `--spec` 中要求的公差会与典型能力比较：中心厚度、外形、半径、面形 PV 和斜率误差。

- 曲面：`PLANE`、`SPHERE`、`CONIC`、`EVEN_ASPHERE`。导数为解析计算。圆锥曲面定义域端点处，若根号内无量纲数值的绝对值
  不超过 1 处浮点间距的 8 倍，正负都按零计算。外侧平台保持这一端点的矢高。
- 偏离量相对 `VERTEX_AND_RIM` 参考球计算：过顶点和域边缘处轮廓点的球面（无倾斜），两处偏离均为零。平面和球面没有
  偏离量（`NOT_APPLICABLE`）。矢高超过域半径的曲面不存在这样的球，偏离量为 `UNRESOLVED`
  （`REFERENCE_BEYOND_HEMISPHERE`）。
- 曲面形态为 `CONVEX`、`CONCAVE`、`PLANO` 或 `MIXED`（局部曲率正负都有，例如鸥翼形）。
- 局部曲率以凸为正：曲率中心位于玻璃内部时为正。凹面半径取从空气一侧看曲面为凹的位置，子午或弧矢方向。
- 曲面数据经过认证，而不只是采样。每个最大值或最小值（斜率、局部半径、偏离量、偏离斜率、矢高范围）先取 257 个
  采样点并用黄金分割搜索细化，再由分支定界搜索在解析轮廓及其导数上用向外舍入的区间算术给出界。认证的界与实际取到
  的值在舍入误差内（不超过该值的 1e-6）一致时为 `EXACT`；否则该行为 `BOUNDED`，区间从取值点处认证的值到认证的界
  （`NOT_TIGHT`），限值落在区间内时不作判定。轮廓几乎垂直处（例如恰好半球的边缘），舍入噪声可能使结果为 `BOUNDED`。因此两个采样点之间的窄特征不会被漏掉而通过。
- 拐点是子午曲率经过认证的变号点：列出的每个半径处恰好有一次变号。轮廓上有一段无法判定时，拐点数为 `BOUNDED`
  [已证明数, 上界]（`INFLECTION_UNDECIDED`），限值 0 只有在上界为 0 时才通过。曲率符号无法判定时，上下文中不给出
  `surface_form`，凹面半径为 `UNRESOLVED`（`CURVATURE_SIGN_UNDECIDED`）。
- 边缘厚度和最小厚度以同样方式认证：先做采样搜索作为起点，再在两个曲面轮廓的区间包络上做分支定界搜索。旋转对称
  的元件沿半径搜索，并在曲面自身边缘半径处分段；含柱面的元件在外形范围内按 x 和 y 搜索。边缘厚度是沿外形边缘的
  最小值（圆形、旋转对称的元件：外形半径处的厚度）。沿半径在一段平坦区间上取到的最小值，位置报告为该区间的起点。
  该行为 `EXACT`，或者为 `BOUNDED`，区间从认证的下界到实际取到的值（`NOT_TIGHT`）。
- `UNRESOLVED`（该行 `NOT_EVALUATED`）只用于不是有限值（垂直切线）或没有定义的量。
- 超出模型范围：柱面、环面、Zernike、XY 和双锥曲面，锥透镜项以及薄透镜（`OUT_OF_MODEL_SCOPE`）。Project 不含倒角，因此除非要求文件或
  规格文件写明倒角（[见下](#倒角与抛光越程)），`check` 测量的是倒角前的玻璃。显式轮廓请使用 `pose`。

#### 膜层上的入射角

以已保存的运行为来源（`dfx check RUN`）时，对每个空气与玻璃的界面，根据运行记录在 `ray_data.json` 中的光线给出两个指标。光线
包括每条光路的主光线和光瞳光线，涵盖所有光源和波长。这里不会重新追迹。法线取自 Project 所写曲面在记录点处的法线。

检查每个曲面时，若该步标有 `chief.physical[k] = false`，则跳过此步的主光线。例如，在绕过小透镜边缘的光束分支中，
只计入光瞳光线，排除参考轴。没有此标记的旧记录仍按原方式计入所有主光线。要区分两者，可按[源码环境配置说明](../engine-alignment.md#develop-against-an-engine-source)
使用[引擎源码](https://github.com/JunLin615/os-optics)重新运行 Project。

- `coating_incidence_deg`：光线与法线在空气中的最大夹角。从玻璃一侧射来的光按出射角计，因此透镜两面的读法相同。
- `coating_range_excess_deg`：夹角超出该曲面自身膜层记录 `valid_aoi_deg` 范围多少。引擎只用主光线与这个范围比较。
  只写一个设计角度的膜层记录没有给出范围（`COATING_STATES_ONE_ANGLE`）。

`public-screening` 要求增透膜面和未镀膜面的入射角不超过 30°（`FAB.AOI.MAX`，某供应商的宽带膜按 ±30° 给出指标），并要求不超出膜层
自身的范围（`FAB.AOI.RANGE`），两者都是 `ADVISORY`。反射镜、分束镜、滤光片和偏振器没有这类公开限值，对应的限值行为 `DISABLED`。

数值只对记录的光线成立。高斯光束最外圈的光瞳光线约在 1.2 倍光束半径处，并不在通光口径边缘，超出部分不做外推。每个带数值的行都在
消息、`details.covers` 和 `dfx.md` 中写明这一点，例如 "It holds for the 97 recorded rays, out to r = 5.88705 mm of the 7 mm
clear radius (84 %)"。矩形通光口径的通光半径取其半对角线，文字中也会注明。`details` 还给出 `largest_ray_height_mm`、`clear_radius_mm` 和 `covered_fraction_of_clear_radius`。要筛查
充满的通光口径，请运行一个充满口径的光源。没有运行（`NO_SAVED_RUN`）、运行对应 Project 的另一个版本（`RUN_NOT_CURRENT`）或没有
光线穿过该曲面（`NO_RAY_AT_SURFACE`）时，该行为 `NOT_EVALUATED`。

运行只记录了主光线、没有记录所有光源，或只记录了扩展光源的部分光线时，数值为 `BOUNDED`，只是下界：它可以违反限值，但不能满足限值。引擎没有把某条光线继续追迹到该曲面时也是如此（`RAYS_NOT_FOLLOWED`）：光瞳光线接下来遇到的
曲面与主光线不同，例如落在阵列的另一个小透镜上，或从小透镜旁边经过、直接射到后面的大透镜上。

#### 通光口径与镜座

`mount_aperture_margin_mm` 是镜座在曲面前留出的自由直径与该曲面通光直径之差的一半，两者按同心计算。镜座遮住部分通光口径时为负，
由 `FAB.CA.MOUNT.MIN` 报告为 `ADVISORY`。Project 不含镜座，因此开口取自要求文件（[`mount_opening_diameter_mm`](#要求文件)：镜座台阶、
隔圈或压圈的内径），否则取自装配计划中夹持该目录透镜的镜座所写的通光口径。两者都没有时，该行为 `NOT_EVALUATED`
`NO_MOUNT_STATED`。它只检查光路，不涉及支承宽度、接触应力和偏心。

### DFA：光学实体与装配计划

来自引擎对 Project 光学实体的检查：光学实体相互重叠、光路上的接触（光从一个实体进入另一个实体处没有空气间隙）、
复合单元的成员超出单元包络、其他实体进入包络。对于同一曲面序列，`DFA.OVERLAP` 还会逐一列出引擎报告的
`AIR` 或 `VACUUM` 间隙两侧的曲面（如 `A/S2+A/S3`），计入该间隙的 `SURFACES_INTERSECT` 错误，并在
`details.engine_gap` 中保留间隙数据。各片玻璃的厚度仍由 DFM 单独测量。

`min_air_gap_mm` 是相邻两个透镜、胶合组或反射镜之间的最小空气间隙，可在同一序列内、复合单元内或组件之间，例如
`L1/S2+L2/S1`。`public-screening` 没有对应的规则，可在自己的档案中添加。测量方法见[壁厚与空气间隙](#壁厚与空气间隙)。

来自装配计划修订版中记录的发现项：按类别计数（碰撞、光束间隙、
接口不匹配、支撑、平台摆放、调整、未装镜架的光学件、缺失机械数据、未验证的斜向间隙、其他），以及
`plan_error_finding_count`：引擎严重级别为 `ERROR` 的所有发现项，不论代码。在 `public-screening` 中，重叠、光路
接触和计划错误（`DFA.PLAN_ERRORS`）为 `HARD`；各类别规则为 `ADVISORY` 或 `MANUAL`。计划未评估的检查会把计数扩展
为区间，因此限值 0 绝不会被静默满足。没有计划时，各计划行为 `NOT_EVALUATED` `NO_ASSEMBLY_PLAN`；属于其他 Project
的计划为 `PLAN_PROJECT_MISMATCH`。

`plan_insertion_blocked_count` 采用计划自身的装配顺序。对每个接杆座、接杆和镜座，它统计先装好的零件中（不含它自己的支承件）有几个
挡在它竖直放下所经过的空间里。最终布局没有碰撞时仍可能不满足，例如先装的宽镜座伸到了后装接杆座的位置上方。零件形状取引擎检查布局时
所用的方盒，以及计划为客户零件、光源、声明的包络或锚定光学件预留的包络（取其外接方盒；其下方保持空出的立柱不算实体）。两者都没有的
零件（例如没有包络的客户零件）使计数保持开放。计数只说明有方盒挡路，倾斜放入或换一个顺序也许能避开，`DFA.PLAN_INSERTION` 要求人工审查
（`MANUAL`）。以下情况没有建模，并列在每行的 `details.not_modelled` 中：侧向、倾斜或旋入式装入（计划只给位置，不给路径）；镜筒或组合
单元中的透镜（计划把单元作为一个零件放置）；光学件如何装入镜座、客户如何安装自己的零件（`details.own_insertion_not_modelled` 列出
这些条目）。

`plan_access_region_blocked_count` 统计手、工具或调整所需空间中的实体数。Project、计划和机械文档都没有写明这一空间，因此在要求文件中
声明（[`access_regions`](#操作空间)）。每个区域一行，`plan:r0002/access:ID`：`AT_PLACEMENT` 统计该区域所属条目之前装好的零件，
`ASSEMBLED` 统计所有已放置的零件。客户包络下方一直到台面保持空出的立柱（`reserve_column`，引擎的布局检查把它作为预留空间：位于转动后包络各角点的世界坐标轴对齐外接盒之下，比偏航或倾斜包络本身的投影更宽，向上直到零件所计实体的底面）
是客户自己的支架所在之处，任何输入都没有给出其形状。绕自身轴线滚转的水平圆柱，引擎还会预留其世界坐标轴对齐外接盒在圆柱实体两侧的角部；
Kit 在那里只计圆柱实体本身，即零件实际占据的空间，因此位于这些角部的区域不会被它阻挡。区域伸入该立柱时计数保持开放（`CUSTOMER_SUPPORT_NOT_KNOWN`），因此绝不会通过。
每行在 `details.not_modelled` 中列出：光学件视为在其镜座方盒之内，客户如何安装自己的零件没有建模。计数大于 0 时 `DFA.PLAN_ACCESS.ZERO` 要求人工审查（`MANUAL`）。没有声明区域时，该规则的行
`access_purpose` 为 `NONE`，由 `DISABLED` 缺口行 `DFA.PLAN_ACCESS.NO_REGIONS` 覆盖，只出现在覆盖记录中。

### DFT：曲面面形检测

对每个曲面在其面形检测域上，用档案中每种检测方法的包络（形状、面型、检测直径、R 数 |R| / D、斜率、偏离量、偏离斜率、
拐点、矢高深度——域内最大与最小矢高之差）检查：`FEASIBLE`、`INFEASIBLE` 或 `UNDETERMINED`。两个计数表示几何可行性而非精度：标准面测方法
（`form_test_methods_standard_count`）和包括 CGH 零位补偿等专用工装在内的面测方法（`form_test_methods_any_count`）；
存在未定的方法时计数为区间。比值 `T / (2U)`（`form_test_uncertainty_ratio`）比较所要求的面形 PV 公差 T 与某方法
经过认定的扩展不确定度 U（依据为 `USER_QUALIFIED`、`CALIBRATION_REPORT` 或 `SUPPLIER_STATED`）；公开的精度、噪声
或重复性数字从不用作 U。

- **一次一种配置。** 方法可以列出 `configurations`，即它所代表的实际配置（例如每个标准球镜一种）。配置的包络键
  替换方法的同名键，但 `requires` 是合并（两者的并集）。只有当某一种配置同时满足全部条件时方法才是 `FEASIBLE`；
  所有配置都不满足时为 `INFEASIBLE`；否则为 `UNDETERMINED`。该行的明细列出每种配置的结论；有多种配置可行时，
  写出能覆盖检测域的最慢锥角那一种（`min_r_number` 最大）。
- **标准球镜。** 在 `public-screening` 中，每个 4 英寸标准球镜覆盖一段 R 数：从其锥角（`min_r_number`）到锥角的
  6 倍（`max_r_number`），在此范围内带 6 倍光学变焦的主机（Zygo 设置指南）仍能得到满幅干涉图；所引的 Verifire HD
  为 1 倍固定光学。凸面还要求 `|R|` 不超过球镜的工作距离。检测直径由零件半径处的锥角限定，而不是由光束直径限定。
  R 数超出所有标准球镜范围（19.95）且不超过 50（Zygo 的会聚/发散镜范围）时为 `UNDETERMINED`；11 到 19.95 之间
  F/2.4 和 F/3.3 的范围仍然适用。大于 50 需要定制球镜，方法为 `INFEASIBLE`。基于球镜的拼接测量对曲面为 `UNDETERMINED`，直到供应商写明所用球镜；平面
  零件不受影响。
- **偏离量的参考球。** 检查器按 `VERTEX_AND_RIM` 球计算偏离量。含偏离量限值的包络须写明其来源所用的球
  （`departure_reference`）：
  - `VERTEX_AND_RIM`：与检查器相同，直接比较；
  - `MINIMAX_SPHERE`：使最大偏差最小的球（含平移）。检查器的值是它的上界：不超过限值为 `PASS`，超过为 `UNKNOWN`；
    偏离斜率为 `UNKNOWN`；
  - `UNSTATED`：两个偏离量条件都是 `UNKNOWN`。

  平面和球面在任何约定下都没有偏离量。
- **U 的适用范围。** 认定的 U 须写明适用范围：`applies_to`（与限值行相同语法的范围条件，作用于面形检测的上下文：
  `surface_shape`、`surface_form`、`material`、`element_shape`、`outline_diameter_mm`、`clear_diameter_mm`、
  `test_diameter_mm`、`characteristic`、`domain`），和/或 `subjects`（元件 ID 如 `A1`，或曲面如 `A1/S1`）。两者都
  未写的 U 不会用于给出数值：该行为 `NOT_EVALUATED` `UNCERTAINTY_UNBOUND`。`conditions` 只是说明，从不参与判断。只有全部条件成立、且（若给出
  `subjects`）列出了该曲面的 U 才给出数值。某个条件不成立或曲面未列出时，该行为 `NOT_EVALUATED`
  `UNCERTAINTY_NOT_APPLICABLE`；上下文缺少某个属性时，该行为 `NOT_EVALUATED` `UNCERTAINTY_APPLICABILITY_UNKNOWN`，
  若另有方法的 U 适用则为区间。如果 `applies_to` 的条件对任何曲面都成立（例如只写 `test_diameter_mm` `(0,)`），又没有
  `subjects`，则按所写使用，即用于该方法能测的每个曲面。此时报告的 `notices` 和 `dfx profile validate` 的 `warnings`
  会指出该方法，以免把针对某个零件认定的 U 误当作通用值。

有界的曲面数据只有在其认证的界满足时才判定谓词。拐点数在证明存在一个拐点时即不通过，只有在不可能有拐点时才通过。

## 壁厚与空气间隙

```bash
os-optics-kit dfx geometry docs/examples/dfx/project.json
```

`dfx geometry` 只回答一个问题：玻璃在哪里最薄，哪两个光学件在哪里最近？它读取一个 Project 或已保存的运行，不需要档案，
也不写文件。标准输出中的 `geometry` 与 `optimize` 给[最佳候选](optimize.md#壁厚与空气间隙)附上的记录相同：`minimum_wall`、
`minimum_air_gap`，以及 `findings` 中每一处不正常的壁厚或间隙。给出 `--profile` 或 `--overlay` 时，还会应用其中对
`min_thickness_mm`、`edge_thickness_mm` 与 `min_air_gap_mm` 的限值。

透镜或反射镜的邻件是它两侧曲面所朝向的最近光学件；如果旁边另有更近的一件（例如折叠光路另一臂上的透镜，
或边缘绕过中间较小透镜而靠近的透镜），也算邻件。
测量方式有两种，由 `measured` 说明：

- `ALONG_AXIS`：两面同轴，在共同外形上沿轴测量，采用与玻璃厚度相同的有证书搜索。负值表示两面交叉。
- `SHORTEST_DISTANCE`：其他所有位置关系（倾斜、偏心、并排、相互转过角度的柱面）。它是两个完整实体在空间中的最短距离，
  包括曲面、平边和侧壁，直接由曲面方程计算，不经过网格。`location.on` 给出两端所在的曲面，侧壁记为 `EDGE`。在倾斜的边缘处，
  它比沿轴距离更短。

`minimum_mm` 是两个 `points_mm`（设计坐标系）之间的距离，`bound_mm` 是任意两点都不会小于的值，`uncertainty_mm` 是两者之差：
不超过 1e-6 mm，间隙大于 10 mm 时不超过其 1e-7。两个半径几乎相等的面可能先用完搜索预算，此时 `tight` 为 `false`，
不确定度也更大。

| 结果 | `status` 与原因 |
| --- | --- |
| 两个实体占用同一空间，或同轴的两面交叉 | `GEOMETRY_ERROR`，`BODIES_OVERLAP` 或 `SURFACES_CROSS` |
| 两个实体接触 | `WARNING`，`CONTACT` |
| 过近，无法区分间隙与接触 | `UNRESOLVED`，`NOT_TIGHT` |
| 搜索不支持的面形，如 Zernike 面形或带孔的反射镜 | 透镜为 `UNRESOLVED` 并带相应代码；反射镜列入 `not_measured` |
| 同一元件内胶合的玻璃 | 列入 `cemented`：按设计接触，不算间隙 |

反射镜连同 Project 给出的基底一起测量；没有给出基底时只计反射面，两个这样的反射镜交叉时报告为 `CONTACT`。
棱镜、光阑、没有曲面数据的平板和镜座不作测量，其中的光学件列在 `not_measured` 中，它们是否重叠由
`os-optics project check` 检查。

| 问题 | 命令 |
| --- | --- |
| 这个设计哪里最薄、哪里最近？ | `dfx geometry` |
| 优化返回的候选在实体上是否可能？ | `optimize` 的 `best.geometry` |
| 是否满足车间的限值，并需要存档报告？ | `dfx check`，使用含相应规则的档案 |
| 各实体是否重叠，包括棱镜和镜座？ | `os-optics project check`、`os-optics assembly plan check` |
| 在某个焦位，指定的间隙、支承和遮光罩是否留有余量？ | `dfx pose` |
| 导出的文件是否保留了壁厚与间隙？ | `export compare` |

## 核查单个焦位指令

`dfx pose` 在 Project 副本上沿设计坐标 +Z 施加带符号的单次位移，单位为 mm，然后重新调用引擎检查实体。
请提供**执行该指令之前**的 Project。命令不读取历史装配计划的判断，也不自行对焦。
[示例工装](../examples/dfx/assembly.json) 已绑定[示例 Project](../examples/dfx/project.json)。

```sh
os-optics-kit dfx pose docs/examples/dfx/project.json --identity
os-optics-kit dfx pose docs/examples/dfx/project.json --assembly docs/examples/dfx/assembly.json --focus-mm -0.1 --profile public-screening
```

示例中实际指令下的侧胶前缘余量约为 0.845 mm，扣除声明的 0.9 mm 不利偏差后，全限余量为负。请同时查看两项结果。

- `outcome` 汇总该指令下的 `checks`。`TRAVEL` 使用闭区间 `travel_mm`，`negative_travel` 标记负指令。
  实际求值的净空非正或引擎报错时为 FAIL。没有确定失败且存在未决项时为 UNKNOWN。
  正常出报告退出 0，输入被拒退出 4。
- `full_limits` 覆盖指定的净空项目，在行程闭区间内逐项扣除给定的最不利单边偏差。刚性平移下，
  有符号轴向间距的最小值在行程端点取得。移动座圈按整个扫过的轴向带与其他镜片比较，两座圈的中心也可能
  在行程内部交会。全限结果单列，不计入抽样件数，也不能证明未列出的零件安全。
- `--profile` 或 `--overlay` 增加 `manufacture`，用既有最薄厚度、边厚规则评估所测轮廓。
  请查阅覆盖记录中禁用的适用范围和没有规则的度量。加工限值按档案策略判断，与实体干涉分开。

### 工装与轮廓输入

设计工装时，将 `--identity` 返回的引擎内容哈希填入 `project_hash`。出现
`ASSEMBLY_PROJECT_MISMATCH` 时应按新处方复核座圈设计。`moving` 列出一起移动的顶层组件 ID。
使用已经选定单一配置的 Project。长度均为 mm。以下项目至少指定一项。

| 字段 | 几何含义 |
| --- | --- |
| `pairs` | 沿设计 +Z 排列的 ID 对，例如 `[["A","B"],["B","cover"]]`。在两件的共同半径域内，后件前表面减前件后表面，得到带符号的轴向气隙。`gap_allowance_mm` 可对每一对扣减。 |
| `seats` | 按镜片 ID 指定同轴座圈，零指令下的 `z_mm`、`width_mm`、`inner_radius_mm`、`outer_radius_mm` 及居中的 `bond_width_mm`。座圈跟随该镜片的指令。`front_allowance_mm`、`back_allowance_mm`、`radial_allowance_mm` 分别扣减胶带前、后、径向余量。另查座圈与其他列出的镜片和座圈是否干涉。 |
| `hood` | `parts` 列出前罩内的镜片及其座圈。`bore_radius_mm` 为筒内半径。唇边后表面为 `lip_z_mm + slope * (r - opening_radius_mm)`，斜率默认为零。设 `moving` 为 true 时前罩随组移动。`axial_allowance_mm`、`radial_allowance_mm` 分别扣减唇边和筒内余量。 |
| `rims` | 按组件 ID、面 ID 两级映射给出引擎 `RimSpec` 的参数。必填 `outer_radius_mm`，可选 `shoulder_radius_mm`、`bevel_width_mm`、正值 `bevel_slope`。扩径时须同时指定两面，外半径相同。引擎缺少显式轮廓接口时，这些请求记为 UNKNOWN。 |

偏差是调用者给出的非负单边叠加量，省略时为零。座圈和前罩轴线与设计 Z 轴重合。
侧胶只核查轴向是否越界和径向是否有净空。胶流、强度和光束遮挡需要另行验证。

工装尺寸、轴向位移和偏差按各输入数值可往返转换的最短十进制表示计算。共同位移先抵消，报告中的净空再向外舍入。
例如，中心在 3.9 mm、宽 0.2 mm 的胶带末端恰好位于 4 mm，与 4 mm 处的后表面接触，二者一起平移后仍为 FAIL。
座圈内半径为 10.3 mm、镜片半径为 10 mm 时，扣除 0.3 mm 径向偏差后余量恰好为零，仅全限检查判为 FAIL。

座圈可穿过前罩开口时，`HOOD_TO_SEAT_OPENING` 检查径向偏差是否可能使座圈进入唇边下方。
若有这种可能，行程内始终保持轴向净空仍可通过。全限行中的 `radial_mm` 和 `axial_mm` 分别给出两向余量。
轴向检查计入轴向偏差，并取径向偏差范围内可能接触的唇边最高点。两向余量同时非正时判为 FAIL。

### 几何证据

指定截面支持旋转对称的圆形双面单片。对同轴面，连续搜索按有效轮廓、相切圆肩、平台和倒角的分界点分段。
返回实际求值 `value_mm`、有证明的下界 `lower_mm`、半径 `r_mm`、对应面段、收敛标记 `tight`
和预算耗尽标记 `exhausted`。距离沿轴向度量。有倾斜或偏心时，可用分离平面或包围整个实体的
径向闭区间给出单边下界。单靠非正下界不能认定干涉。不支持的面形记为 UNKNOWN。

同轴气隙的 `points_mm` 给出最差半径处两个端点的设计坐标。在多对部件中，`minimum_air_gap.pair`
指出最小实际求值对应的部件对，`bound_pair` 指出最小下界对应的部件对。任一对缺少下界时，汇总下界保持未知。

原有 `ENGINE_SOLIDS` 结果与显式 `ENGINE_RIMS` 结果并存。在 `dfx check` 中，透镜实体遭拒时，
DFM 详情保留引擎的原始发现及可用的对应厚度记录。有限实体正厚度可以和外推轮廓拒算同时存在。
两者均不能证明光路无阻。

公差研究中，抽样前调用 `os_optics_kit.dfx.assembly.validate_assembly(assembly, nominal_project=base)`，
逐件调用 `check_pose(actual, assembly=assembly, focus_mm=command, nominal_project=base)`。
`base` 始终是同一份原始 Project，`actual` 是本件施加误差后、补偿前的 Project。
结果保留原始、扰动和执行指令后三份 Project 的哈希及工装摘要。逐件统计使用实际姿态结论。

## 要求文件

`--requirements REQ.json`（schema `os-optics-kit.dfx-requirements`，版本 1）：

```json
{
  "schema": "os-optics-kit.dfx-requirements",
  "schema_version": 1,
  "defaults": {"surfaces": {"*": {"form": {"pv": {"value": "0.5", "unit": "um"}, "definition": "IRREGULARITY"}}}},
  "parts": {
    "L1": {"centre_thickness_tolerance_mm": "0.05",
           "outline_tolerance_mm": {"plus": "0", "minus": "0.05"},
           "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}, "definition": "TOTAL",
                                        "test_domain": {"diameter_mm": "36"}},
                               "slope_error": {"value": "1", "unit": "um/mm", "window_mm": "1"},
                               "radius_tolerance": {"percent": "0.1"},
                               "polishing_overrun_mm": "1.5",
                               "mount_opening_diameter_mm": "37"},
                        "*": {"form": {"indication": "3/ 2(0.5); λ = 632.8 nm"},
                              "chamfer": {"width_mm": "0.3", "angle_deg": "45"}}}}
  }
}
```

- 数字可以是 JSON 数字或十进制文本，按精确值读取：须为 0，或绝对值在 1e-12 到 1e12（不含）之间（否则为
  `BAD_NUMBER`）。单位必须写明：面形 PV 和 RMS 用 `nm`、`um`、`mm`，斜率误差用 `um/mm` 或 `nm/mm`。半径公差为
  `{"percent": x}` 或 `{"mm": x}`。
- `parts` 以玻璃元件的确切 ID 为键。条目可以用 `part_id` 写明它[所针对的透镜](cad.md#条目所针对的透镜)：如果该 ID 现在是另一片透镜，
  每份输出都会给出提示和下一步，条目仍照常使用。零件用曲面 ID（`S1`）或按面（`front`、`back`）指定曲面；胶合透镜增加或去掉一层时，
  按面指定的值留在原来的面上。曲面字段依次取自零件的该曲面条目、零件的 `"*"`、defaults 的 `"*"`；`null`
  表示“无要求”，并屏蔽下层的值。
- `form.definition` 写明 PV 包含什么：`IRREGULARITY`（去除光焦度后的偏差，如 ISO 10110-5 的不规则度）或 `TOTAL`
  （相对名义面形的全部偏差，含光焦度）。公开的面形等级是不规则度等级，因此内置面形行只比较 `IRREGULARITY` 要求。
  `TOTAL` 要求为 `NOT_EVALUATED` `NO_LIMIT_IN_SCOPE`；未写 `definition` 的要求为 `NOT_EVALUATED`
  `SCOPE_ATTRIBUTE_UNKNOWN`。
- `test_domain` 默认为通光口径，或为 `{"diameter_mm": x}`。内置面形等级对应通光口径：检测域大于该面的通光口径时
  找不到限值（`NOT_EVALUATED`）。
- `slope_error` 是评价窗口 `window_mm` 内的峰值斜率误差（例如 1 mm 窗口内 1 µm/mm）。不同窗口下的斜率误差不能相互
  比较，因此限值只在它写明的窗口上适用（范围属性 `slope_window_mm`）。内置限值对应 1 mm 窗口：其他窗口的要求，或未写
  `window_mm` 的要求，结果为 `NOT_EVALUATED`（`NO_LIMIT_IN_SCOPE` 或 `SCOPE_ATTRIBUTE_UNKNOWN`），不会是 `PASS`。
  `cad export` 的透镜规格没有斜率误差字段；含斜率公差的 `3/` 文本不作解释。
- `chamfer` 和 `polishing_overrun_mm` 见[下文](#倒角与抛光越程)。
- `mount_opening_diameter_mm` 是镜座在曲面前留出的自由直径（[通光口径与镜座](#通光口径与镜座)）。整支镜筒可在 `defaults` 下只写
  一次：`"surfaces": {"*": {"mount_opening_diameter_mm": "19"}}`。
- `form.indication` 用 [ISO 10110 `3/` 标注](#iso-10110-面形标注)写明面形要求，代替 `pv`、`rms` 和 `definition`。
- `text`（光圈数、波长数）作为声明携带，从不解释，即使它看起来像 `3/` 标注：需要数值的指标报告
  `UNINTERPRETED_DECLARATION`。
- 要求文件中写出的字段会替换规格文件中同名字段的值；每个值都记录其来源。无效文件被拒绝为 `REQUIREMENTS_INVALID`，
  并列出所有问题。

### 操作空间

`access_regions` 声明装配计划中某个零件处工具、调整或手所需的空间：

```json
"access_regions": [
  {"region_id": "M1-knobs", "holding": "L1", "purpose": "ADJUSTMENT", "needed": "ASSEMBLED",
   "box_mm": {"min": ["-35", "-20", "0"], "max": ["-12", "20", "40"]}, "note": "tip/tilt knobs at the back"},
  {"region_id": "H2-screw", "item": "hld-2", "purpose": "TOOL", "needed": "AT_PLACEMENT",
   "box_mm": {"min": [15, -6, 2], "max": [60, 6, 14]}}
]
```

| 字段 | 含义 |
| --- | --- |
| `region_id` | 唯一；字母或数字开头，其后为字母、数字和 `. _ -` |
| `item` 或 `holding` | 二者取一：计划条目 id（`hld-2`、`mnt-1`），或光学件的设计实例，指承载它的条目（其镜座） |
| `box_mm` | 该条目自身坐标系中的方盒，即其机械标识和计划位姿所用的坐标系；每个轴上 `min` 小于 `max` |
| `purpose` | `TOOL`（紧固件处的扳手或螺丝刀）、`ADJUSTMENT`（调节件处的手或工具）、`HAND`（放置或扶持零件的手）；即该行的范围属性 `access_purpose` |
| `needed` | `AT_PLACEMENT`（按计划顺序安装该条目时）或 `ASSEMBLED`（所有零件就位后） |
| `note` | 可选文本 |

区域由你声明，不做任何推断。计划修订中不存在的条目的区域为 `NOT_EVALUATED` `ACCESS_ITEM_NOT_IN_PLAN`；没有计划时为
`NO_ASSEMBLY_PLAN`。零件的位姿若不只是绕竖直轴转动，其区域按外接方盒计（`details.region_box` 为 `BOX_AROUND_TURNED_REGION`）。

### ISO 10110 面形标注

要求文件的 `form.indication` 和透镜规格的 `form` 写的是 ISO 10110-5 标注：`3/A(B/C) RMSx < D; λ = E`。检查器把其中的
不规则度 B 换算为纳米，作为 PV 公差使用，定义为 `IRREGULARITY`。该行的消息和 `dfx.md` 中的测量值都写出换算过程：

```text
Surface form PV tolerance: tighter than the precision grade: 136.5175 nm does not meet >= 158.2 nm
(SCR.FORM_PV.PRECISION.CONVENTIONAL, ADVISORY). '3/ 2(0.5)' states B = 0.5 fringe spacings of 546.07 nm / 2 =
136.5175 nm PV (wavelength not stated: the ISO 10110-5 default).
```

| 项 | 读法 |
| --- | --- |
| 不带单位的数字 | 条纹间隔数；一个条纹间隔等于半个检测波长的表面高度 |
| 带 `nm` 或 `µm` 的数字 | 表面高度，不需要波长 |
| `λ = E` | 检测波长，单位 nm；未写时取 546.07 nm。2015 版要求写明，建议写上 |
| A | 光焦度（矢高）偏差，单独报告；不与 B 相加，也不换算为半径公差 |
| B | 不规则度峰谷值。A = 0 时它包含全部偏差，定义为 `TOTAL` |
| C、`RMSt`、`RMSi`、`RMSa` | 以 nm 报告。RMS 值从不换算为 PV：两者之比取决于误差形状 |

`dfx.json` 的 `details.requirement.reading` 保存读出的标注、以纳米写出的同一标注和波长。
得不到 PV 的文本为 `NOT_EVALUATED`，消息说明原因：

- `NO_PV_TOLERANCE`：B 为短横或零，或公差针对每个小区域，如 `(all Ø 20)`。
- `UNINTERPRETED_DECLARATION`：文本未被读取。例如波长数（`λ/4`，可能指表面，也可能指波前）、柱面形式 `3/AX;AY(B)`、
  同一文本中有的数字带单位而有的不带，以及 `1,000`（逗号可能是小数点，也可能是千位分隔符）。

以上读法依据
[1996](https://cdn.standards.iteh.ai/samples/18091/bab82f9168ac4fd0ad94e9fc3c170fca/ISO-10110-5-1996.pdf)、
[2007](https://cdn.standards.iteh.ai/samples/42362/31fa7cfd527c4bd58d500c06e15ab7c1/ISO-10110-5-2007.pdf) 和
[2015](https://cdn.standards.iteh.ai/samples/57566/28b8c4d8e74f405ebe2f2a23b9d7db6d/ISO-10110-5-2015.pdf) 版的公开样页，以及
[亚利桑那大学的讲义](https://wp.optics.arizona.edu/visualopticslab/wp-content/uploads/sites/52/2016/08/Section5Slides.pdf)。
未读 2026 版。Python 代码可以单独使用读写功能：`os_optics_kit.iso10110`（`parse_form`、`in_nanometres`、`format_form`；
[`0/` 至 `6/` 的各代号](cad.md#iso-10110-文本)用 `reading`）。

### 透镜规格中的其他文本

`dfx.json` 的 `spec_texts` 和 `dfx.md` 中的一张表列出 `--spec` 的 `0/`、`1/`、`2/`、`4/`、`5/`、`6/` 文本，以及每条文本
[换算成固定单位的含义](cad.md#iso-10110-文本)或未能读取的原因。粗糙度按原文列出。其中两个数值可以与限值比较：

| 指标 | 来源 | 不能与之比较的量 |
| --- | --- | --- |
| `centring_tilt_arcsec` | `4/` 的表面倾斜 | 光束偏转角、边缘厚度差 |
| `imperfection_size_mm` | `5/` 的尺寸，即最大疵病面积的平方根 | scratch-dig 数字 |

内置档案没有针对它们的规则：其公开来源没有给出这两个量的限值，或没有说明所给数值是哪一个量。请在叠加层中写明加工厂的能力。
下例会标出严于 1 角分的要求：

```json
{
  "schema": "os-optics-kit.dfx-profile", "schema_version": 1, "kind": "OVERLAY",
  "profile_id": "my-shop", "profile_version": "1", "status": "SUPPLIER_STATED",
  "sources": [{"source_id": "SHOP", "title": "Centring statement", "publisher": "My shop", "evidence_type": "USER_DECLARATION"}],
  "rules": [{"rule_id": "SHOP.TILT", "family": "DFM", "metric": "centring_tilt_arcsec", "comparator": ">=",
             "title": "Surface tilt tighter than the shop holds"}],
  "limits": [{"limit_id": "SHOP.TILT.1", "rule_id": "SHOP.TILT", "scope": {}, "value": "1", "unit": "arcmin",
              "policy": "ADVISORY", "basis": "SUPPLIER_STATED", "source_refs": ["SHOP"]}]
}
```

此时未能读取的文本为 `NOT_EVALUATED`，原因是 `UNINTERPRETED_DECLARATION`。`5/T3` 这样的可见度等级没有给出尺寸，
也是 `NOT_EVALUATED`（`NO_IMPERFECTION_SIZE`）。

### 倒角与抛光越程

两者都是可选项，按曲面填写。都不写时，各行结果与以前相同。

`chamfer` 是曲面与圆柱侧面相交处的保护性倒角：`{"width_mm": "0.3", "angle_deg": "45"}`，或用 `"none"` 写明该边没有倒角。
`cad export` 的规格文件有同样的字段，`check --spec` 会读取它。含义与图纸上的标注一致：`width_mm` 是倒角面的宽度，
`angle_deg` 是倒角面与光学面在相接处的夹角。因此 0.3 mm × 45° 在平面的边缘上去掉 0.3 sin 45° = 0.212 mm，在曲面上略有增减。

- **从哪些量中扣除：** 边缘厚度（`edge_thickness_mm`），扣除后即倒角后剩余的圆柱侧面长度；以及最小厚度，在倒角后的截面
  上搜索。明细列出每个倒角的来源、沿侧面的长度（`axial_mm`）和沿径向的长度（`radial_mm`）。
- **不从哪些量中扣除：** 尚未倒角的加大毛坯、通光口径余量以及各曲面域。`cad export` 图纸和 `export manufacturing` 表中的
  边缘厚度同样是倒角前的值。
- 按名义宽度扣除，不叠加规格文件的 `width_tolerance_mm`。要按最坏情况筛查，请写最大宽度。
- 只对圆形、旋转对称的零件建模。对其他零件，或倒角不能同时与曲面和侧面相交时，该行为 `BOUNDED`，以未倒角的厚度为上界
  （`CHAMFER_NOT_MODELLED`）：高于该厚度的限值仍判为不满足，任何限值都不会判为通过。
- `public-screening` 只对 `CNC_ASPHERE` 和 `PRECISION_GLASS_MOLDING` 给出成品边缘厚度的限值（`FAB.ET.MIN`）。常规抛光的
  透镜按加大毛坯检查，最小厚度没有规则，因此全球面透镜上的倒角不会改变任何一行。可在[自己的档案](#自定义限值)中添加这些限值。
- `dfx pose` 的 `bevel_width_mm` 是另一个量：显式轮廓上斜边的径向宽度。

`polishing_overrun_mm` 是抛光工具超出通光口径的径向距离。它增加 `OVERRUN` 域：从光轴到通光半径加该距离，指标与 `CLEAR`、
`MACHINED` 相同（`L1/S1@OVERRUN`）。越程超出外形时，按曲面公式继续延伸，如同在加大毛坯上一样，明细写明超出多少
（`beyond_outline_mm`）。越过曲面自身边缘进入外侧平台时，为 `OUT_OF_MODEL_SCOPE`（`OVERRUN_BEYOND_SURFACE`）。

`public-screening` 没有 `OVERRUN` 的限值，因此这些行为 `NOT_EVALUATED` `NO_LIMIT_IN_SCOPE`，只给出实测值。要作判定，请在
[自己的档案](#自定义限值)中添加 `domain` 为 `OVERRUN` 的限值行。

## 内置档案

`public-screening` 2026.12.4 是基于公开数据的筛查，未经供应商认可。每个限值都是公开的典型能力、公开的仪器量程或
明示的筛查假设，并附出处；推导出的行（`DERIVED_SCREENING`）写明它依据的假设。它不含扩展不确定度，因此在你补充之前
`T / (2U)` 规则为 `NOT_EVALUATED`。标为 `DISABLED` 的行是没有公开来源的范围，它们不产生行，只出现在覆盖记录中。

[Forbes（2011）第 1 节](https://opg.optica.org/oe/fulltext.cfm?uri=oe-19-10-9923) 将
`FAB.DEPART_SLOPE.MAX.SUBAPERTURE` 采用的 2 µm/mm 斜率参考值归于 Kumler。两条引文指向同一依据。
第 2 节用法向偏离量斜率的均方根估算干涉条纹密度。套件筛查的是轴向偏离量径向导数的绝对值峰值。
图 5 的偏离量取决于干涉仪设置，不能用来给 `FAB.DEPART.MAX` 增加限值。

筛查行（`SCR.*`：中心厚度、外径、半径、面形和斜率误差公差）的范围限定为 `element_shape` `ROUND`：所引出处列出的
都是圆形透镜。矩形元件的要求为 `NOT_EVALUATED` `NO_LIMIT_IN_SCOPE`，直到你依据适用于矩形零件的出处添加限值行。

限值按工艺划定范围。`PLANE` 和 `SPHERE` 默认使用 `CONVENTIONAL_POLISHING`，`CONIC` 和 `EVEN_ASPHERE` 默认使用
`CNC_ASPHERE`；`MRF_FINISHING`、`PRECISION_GLASS_MOLDING` 和 `ASPHERE_POLISH_IN` 只能通过 `--process` 使用，它对
每个测量强制使用同一工艺。金刚石车削不在这个玻璃透镜档案内。

```bash
os-optics-kit dfx profile show --format md --out profile.md
```

## 将公差行用于抽样研究

`dfx profile tolerance` 沿用 `--profile` 和 `--overlay` 选项。Python 可将合并后的档案传入
`os_optics_kit.dfx.tolerance.tolerance_spec(profile, spec, mapping)`。先准备独立抽样的公差规格，
写明种子、样本数和参数编辑操作。只给需要自动填入的参数留空 `distribution` 字段（省略该键）。
每个参数选一条已启用的中心厚度、外形尺寸或顶点半径公差行。请核对零件和工艺在适用范围内，
并确认编辑操作改变所需尺寸。转换器只读取指定的行，不检查 Project。

例如，长度参数 `R1` 已明确给出名义半径，可在 `map.json` 中写入以下映射。
硬边界内均匀分布只用于演示。该命令没有默认分布。

```json
{"parameters":{"R1":{"limit_id":"SCR.RADIUS_TOL.PRECISION.CONVENTIONAL","center_offset":0}},
 "by_basis":{"PUBLISHED_TYPICAL":{"kind":"uniform","coverage":"hard"}}}
```

`center_offset` 表示公差带中心相对名义值的偏移，采用参数单位。对称公差带也要写明。
半径百分比按名义半径的绝对值换算。例如 32.73212 mm 的 0.1% 对应半带宽 0.03273212 mm。
若使用截断正态分布，可为该依据指定 `{"kind":"normal","coverage_sigma":2,"truncate_sigma":4}`。
此例将标准差设为半带宽的一半，在距中心四个标准差处截断。这两个数值都由调用方指定。

运行 `dfx profile tolerance spec.json --mapping map.json --out filled.json`，将 `filled.json` 交给
`tolerance`。只核对抽样可使用 `--draw-only`，再对研究目录运行 `tolerance --verify-seed`。
输出规格、抽样记录和汇总在 `dfx_assumptions` 中保留档案摘要、适用范围、来源和映射假设。
修改参数后应重新生成规格。报告中的 PASS 比例仅适用于这些假设下的模拟偏移。

## 自定义限值

把合并后的档案导出为 CSV 表格，在电子表格中编辑，然后直接使用该目录，或导入为 JSON：

```bash
os-optics-kit dfx profile export --out my-profile
os-optics-kit dfx profile validate my-profile
os-optics-kit dfx profile import my-profile --out mine.json
os-optics-kit dfx check docs/examples/dfx/project.json --profile my-profile --out dfx-mine
```

表格包括 `profile.csv`（`field,value`）、`sources.csv`、`processes.csv`、`methods.csv`、`method_specs.csv`、
`method_configurations.csv`（每个方法的每种配置一行，含 `envelope_*` 列）、`rules.csv` 和 `limits.csv`（带 BOM 的
UTF-8；列表项用 `|` 分隔；空单元格表示无值）。`methods.csv` 中 `expanded_uncertainty_applies_to` 写成用 `;` 分隔的
`属性=条件`（例如 `surface_shape=CONIC|EVEN_ASPHERE;test_diameter_mm=[0,40]`），`expanded_uncertainty_subjects` 是
`|` 列表。`PROFILE.md` 是生成的视图，从不读取。导出、导入再导出的结果逐字节相同。导入会拒绝未知或缺失的列、
未知文件或格式错误的单元格（`TABLE_INVALID`，指明文件、行和列）。旧版 Kit 导出的表格没有 `coating_kind` 列，仍可导入。

- 编辑过的导出目录是完整的 `BASE` 档案：用 `--profile` 使用它。修改限值时，把 `profile.csv` 中的 `status` 和所改
  行的 `basis` 设为 `USER_DEFINED` 或 `SUPPLIER_STATED`；`PUBLIC_SCREENING` 层不能含有这两种值，也不能含有任何
  扩展不确定度（`PUBLIC_STATUS_MISMATCH`）。
- 覆盖档案（`kind` 为 `OVERLAY`，有自己的 `profile_id`，状态为 `USER_DEFINED` 或 `SUPPLIER_STATED`）只包含它要
  改的内容：每个条目整体替换基础档案中同 ID 的条目，新 ID 则追加。作为表格目录时，它包含 `profile.csv` 和它修改的
  表格；作为 JSON 时，包含它修改的列表。多个 `--overlay` 按顺序叠加。`dfx profile validate` 在内置档案上校验覆盖
  档案（用 `--base` 指定其他基础档案）。
- `dfx profile export --overlay ...` 把合并后的档案写成一个 `BASE`，状态取最后一层；若公开筛查层的行仍然生效，
  其公开筛查声明会并入 `statement`。
- 限值行：`limit_id`、`rule_id`、范围（枚举属性写作 `A|B`，数值属性写作区间，如 `[10,200]` 或 `[25,)`，单个值写作
  `[1,1]`；空值不作约束）、`value`、`unit`、`policy`、`basis`、`source_refs`、`assumption`、`note`。测量满足其范围的行中最具体的
  一行生效。若有同样或更具体的行依赖测量缺少的属性，该行为 `NOT_EVALUATED` `SCOPE_ATTRIBUTE_UNKNOWN`，不会退回
  到更一般的限值。非 `DISABLED` 的行必须引用已声明的出处。
- 有些范围属性是限值含义的一部分（`dfx metrics` 中的 `defining_scope`）。非 `DISABLED` 的行必须写明它们，否则档案
  被拒绝，并指出该行的路径（退出码 4）：
  - 斜率误差限值行在 `slope_window_mm` 中以 `[w,w]` 写明其数值对应的唯一窗口（内置行为 `[1,1]`）。缺少它的行被拒绝为
    `DEFINITION_NOT_STATED`，`[1,)` 这样的范围被拒绝为 `DEFINITION_NOT_SINGLE`：不同窗口下的斜率误差不能相互换算。
    要筛查其他窗口的要求，请依据写明该窗口的出处添加一行，例如 `process` 为 `CNC_ASPHERE`、`slope_window_mm` 为
    `[100,100]`。
  - 面形 PV 限值行写明 `form_definition`：`IRREGULARITY`、`TOTAL`，或在出处的数值对两者都成立时写
    `IRREGULARITY|TOTAL`。
- `policy`：`HARD`（不满足即 `FAIL`）、`ADVISORY`（`ADVISORY`）、`MANUAL`（`MANUAL_REVIEW`）、`DISABLED`（不评估，
  列入覆盖记录）。

## 示例：难加工，也难装配

案例 [dfx-review](../../cases/dfx-review/README.zh-CN.md) 是一个双透镜聚光镜，光学目标满足，玻璃却很难加工。案例页面带着镜筒压圈
的数据对已保存的运行执行 `dfx check`，并列出得到的各行。

## 示例：能加工，但无法验证

`docs/examples/dfx/` 中有一个 N-BK7 平凸二次非球面透镜（`project.json`：R 50 mm，二次曲面常数 −0.1，中心厚度
6 mm，通光口径 Ø36 mm，外径 Ø40 mm）、它的要求（`requirements.json`：中心厚度 ±0.05 mm，外径 +0/−0.025 mm，S1 面形
0.7 µm PV 不规则度），以及一个用户覆盖档案（`user-uncertainty.json`），为非接触扫描轮廓仪方法（LUPHOScan 类）给出用户认定的
扩展不确定度 U = 100 nm，k = 2，并写明它适用于检测直径不超过 Ø40 mm 的二次曲面和偶次非球面（`applies_to`）。

```bash
os-optics-kit dfx check docs/examples/dfx/project.json --requirements docs/examples/dfx/requirements.json \
  --family dfm,dft --out dfx-example
```

选择了这两个族；DFA 只出现在覆盖记录中。`dfx.md` 中的摘要：

| 族 | 行数 | 状态 | PASS | NOT_EVALUATED | NOT_APPLICABLE |
| --- | --- | --- | --- | --- | --- |
| DFM | 27 | UNKNOWN | 15 | 3 | 9 |
| DFT | 6 | UNKNOWN | 4 | 1 | 1 |

有测量值的 DFM 行都通过，例如边缘厚度 1.84459 mm ≥ 1.0 mm，加工域上的偏离斜率 1.95054 µm/mm ≤ 2 µm/mm，面形 PV
700 nm ≥ 632.8 nm（精密级典型值），均在 `CNC_ASPHERE` 下。其余三行（两行入射角、一行镜座）为 `NOT_EVALUATED`：单独一个
Project 没有追迹光线，也没有镜座。S1 的 DFT 行：

| 规则 | 实测 | 限值 | 结论 | 原因 |
| --- | --- | --- | --- | --- |
| `DFT.FORM_METHOD.STANDARD` | 2 count in [2, 6] | ≥ 1 | PASS | |
| `DFT.FORM_METHOD.ANY` | 2 count in [2, 7] | ≥ 1 | PASS | |
| `DFT.FORM_TUR.MIN` | `MISSING_INPUT` | | NOT_EVALUATED | `NO_QUALIFIED_UNCERTAINTY` |

有两种面测方法（两种三维轮廓仪）在几何上能测到该曲面。计数是区间，因为非零位 Fizeau 和三种拼接方法未定（它们公开的
偏离量限值没有写明参考球，或斜率范围取决于所用的标准球镜），CGH 零位补偿也未定。公开档案没有给出不确定度，所以其中
是否有方法能验证 0.7 µm PV 未作评估。加上覆盖档案：

```bash
os-optics-kit dfx check docs/examples/dfx/project.json --requirements docs/examples/dfx/requirements.json \
  --family dfm,dft --overlay docs/examples/dfx/user-uncertainty.json --out dfx-example-u
```

| 规则 | 实测 | 限值 | 结论 | 原因 |
| --- | --- | --- | --- | --- |
| `DFT.FORM_TUR.MIN` | 3.5 | ≥ 4（`MANUAL`） | MANUAL_REVIEW | `LIMIT_NOT_MET` |

T / (2U) = 700 nm / 200 nm = 3.5，低于 4:1 规则。玻璃可以加工，而 DFT 无法用这种方法验证该规格：放宽面形公差、认定一种
更好的方法，或经评审接受较低的比值。报告中的档案此时为 `my-metrology` 1，`USER_DEFINED`，叠加在 `public-screening`
之上。两次运行都以 0 退出；加上 `--fail-on unknown` 可使其以 1 退出。
