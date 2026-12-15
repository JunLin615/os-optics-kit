# DFX 筛查

[os-optics-kit](../../README.zh-CN.md) · [English](../en/dfx.md) · 简体中文

`os-optics-kit dfx` 对 Project 做可制造性（DFM）、可装配性（DFA）和可测试性（DFT）筛查。它把设计的实测事实（透镜
元件的各项厚度、曲面的斜率和非球面偏离量、光学实体之间的重叠、装配计划中的发现项、能测到某个曲面的面形检测方法）
与能力档案（capability profile）中的限值行逐一比较，每条规则、每个对象写一行：实测值、所用限值、其策略和出处。

它需要显式调用，且只读：套件中没有其他命令会运行它，它也从不修改输入。内置档案收录的是公开的典型能力和明示的
假设，因此报告是对明示限值的筛查，不是供应商的认可。价格、报价、交期、供应商承诺和良率都不在范围内。

## 安装与入口

`python -m pip install os-optics-kit` 安装此命令。`dfx check` 需要引擎 `os-optics`（随套件安装）；
`dfx --help`、`dfx metrics`、`dfx rules ...` 和 `dfx profile ...` 不会导入引擎。

```text
os-optics-kit dfx check SOURCE [--family dfm,dfa,dft|all] [--rule ID] [--skip ID] [--lens ID]
                            [--plan PLAN_DIR] [--requirements REQ.json] [--spec SPEC.json]
                            [--profile NAME|FILE|DIR] [--overlay FILE|DIR] [--process ID]
                            [--out DIR] [--overwrite] [--fail-on none|warning|unknown|fail]
os-optics-kit dfx rules list [--family F] | rules show RULE_ID | rules validate PACK.json|DIR
os-optics-kit dfx profile validate NAME|FILE|DIR [--base NAME|FILE]
os-optics-kit dfx profile show [--format json|md] [--out FILE]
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
  的新鲜度（`inputs.run.freshness`）；
- 装配计划目录（`os-optics assembly plan`）：检查其最新修订版的 Project，或用 `--plan-revision N` 指定；此时 DFA
  族使用该计划。

| 选项 | 含义 |
| --- | --- |
| `--family dfm,dfa,dft\|all` | 要检查的族，可单选或组合（默认 all）；可重复或用逗号分隔 |
| `--rule ID`、`--skip ID` | 只检查这些规则，或排除这些规则 |
| `--lens ID` | 只检查这些玻璃元件（`L1`、`UNIT/L4`、`D1:G2`）；默认检查 Project 中的所有透镜 |
| `--plan PLAN_DIR` | 本 Project 的装配计划，供 DFA 使用（`--plan-revision N`，默认最新修订版） |
| `--requirements REQ.json` | 按零件和曲面给出的公差（见[要求文件](#要求文件)） |
| `--spec SPEC.json` | `cad export` 的透镜规格：使用其中的数值公差，ISO 10110 代码文本只携带不解释 |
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
os-optics-kit dfx check docs/examples/dfx/project.json --family dfm --skip FAB.INFLECTION.MAX \
  --fail-on warning --out dfx-gate
```

## 阅读报告

无论结果如何，`dfx.json`、`dfx.md` 和 `dfx.csv` 都会写入 `--out`。标准输出是一份紧凑的 JSON 摘要（`worst_status`、
`counts`、`families`、`profile`、`gate`）。
`dfx.csv` 每行的最后一列 `notice` 包含配置文件的声明和适用的公开数据筛查提示。单独复制一行到电子表格时，也能看到筛查的适用范围。

- `summary.status`：所选各族中最差的状态；`summary.by_family`：每个族的状态和计数。
- `rows[]`：`rule_id`、`family`、`subject.id`（`L1`、`L1/S2`、`L1/S2@CLEAR`、`L1+L2`、`plan:r0002/mnt-1`）、
  `metric`（`value`、`state`、`unit`、`location`，区间值的 `lower`/`upper`）、`limit`（`limit_id`、`value`、
  `comparator`、`scope`、`policy`、`basis`、`source_refs`、`assumption`）、`outcome`、`status`、`reason`、
  `message`、`details`。
- `coverage`：每条规则的 `state`（`EVALUATED`、`FAMILY_NOT_SELECTED`、`NOT_SELECTED`、`SKIPPED`、
  `DISABLED_BY_PROFILE`、`NO_MEASUREMENTS`）和 `disabled_subjects`；以及 `metrics_without_rules`。
- `profile`（各层及其哈希和合并后的摘要）、`inputs`（各输入及其 SHA-256）、`sources`、`notices`。

| 结论（outcome） | 状态（status） | 何时出现 |
| --- | --- | --- |
| `PASS` | `PASS` | 测量值满足限值 |
| `ADVISORY` | `WARNING` | 不满足，策略为 `ADVISORY` |
| `MANUAL_REVIEW` | `UNKNOWN` | 不满足，策略为 `MANUAL`：由人来决定 |
| `FAIL` | `FAIL` | 不满足，策略为 `HARD` |
| `NOT_EVALUATED` | `UNKNOWN`（几何超出模型时为 `OUT_OF_MODEL_SCOPE`） | 未作判定，`reason` 说明原因：缺数据（`NO_QUALIFIED_UNCERTAINTY`、`UNCERTAINTY_NOT_APPLICABLE`、`UNCERTAINTY_APPLICABILITY_UNKNOWN`、`UNCERTAINTY_UNBOUND`、`NO_ASSEMBLY_PLAN`、`UNINTERPRETED_DECLARATION`）、范围内没有限值（`NO_LIMIT_IN_SCOPE`、`SCOPE_ATTRIBUTE_UNKNOWN`）、超出模型、边界未定（`BOUNDARY_UNRESOLVED`） |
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
外形边缘）——计算：最大斜角、最小凹面局部半径、顶点半径与域直径之比、最大非球面偏离量及其斜率、拐点数。
`--requirements` 或 `--spec` 中要求的公差会与典型能力比较：中心厚度、外形、半径、面形 PV 和斜率误差。

- 曲面：`PLANE`、`SPHERE`、`CONIC`、`EVEN_ASPHERE`。导数为解析计算。
- 偏离量相对 `VERTEX_AND_RIM` 参考球计算：过顶点和域边缘处轮廓点的球面（无倾斜），两处偏离均为零。平面和球面没有
  偏离量（`NOT_APPLICABLE`）。矢高超过域半径的曲面不存在这样的球，偏离量为 `UNRESOLVED`
  （`REFERENCE_BEYOND_HEMISPHERE`）。
- 曲面形态为 `CONVEX`、`CONCAVE`、`PLANO` 或 `MIXED`（局部曲率正负都有，例如鸥翼形）。
- 局部曲率以凸为正：曲率中心位于玻璃内部时为正。凹面半径取从空气一侧看曲面为凹的位置，子午或弧矢方向。
- 曲面数据经过认证，而不只是采样。每个最大值或最小值（斜率、局部半径、偏离量、偏离斜率、矢高范围）先取 257 个
  采样点并用黄金分割搜索细化，再由分支定界搜索在解析轮廓及其导数上用向外舍入的区间算术给出界。认证的界与实际取到
  的值在舍入误差内一致时为 `EXACT`；否则该行为 `BOUNDED`，区间从取到的值到认证的界（`NOT_TIGHT`），限值落在区间
  内时不作判定。因此两个采样点之间的窄特征不会被漏掉而通过。
- 拐点是子午曲率经过认证的变号点：列出的每个半径处恰好有一次变号。轮廓上有一段无法判定时，拐点数为 `BOUNDED`
  [已证明数, 上界]（`INFLECTION_UNDECIDED`），限值 0 只有在上界为 0 时才通过。曲率符号无法判定时，上下文中不给出
  `surface_form`，凹面半径为 `UNRESOLVED`（`CURVATURE_SIGN_UNDECIDED`）。
- 边缘厚度和最小厚度以同样方式认证：先做采样搜索作为起点，再在两个曲面轮廓的区间包络上做分支定界搜索。旋转对称
  的元件沿半径搜索，并在曲面自身边缘半径处分段；含柱面的元件在外形范围内按 x 和 y 搜索。边缘厚度是沿外形边缘的
  最小值（圆形、旋转对称的元件：外形半径处的厚度）。沿半径在一段平坦区间上取到的最小值，位置报告为该区间的起点。
  该行为 `EXACT`，或者为 `BOUNDED`，区间从认证的下界到实际取到的值（`NOT_TIGHT`）。
- `UNRESOLVED`（该行 `NOT_EVALUATED`）只用于不是有限值（垂直切线）或没有定义的量。
- 超出模型范围：柱面、环面、Zernike、XY 和双锥曲面，锥透镜项以及薄透镜（`OUT_OF_MODEL_SCOPE`）。不建模倒角或
  斜边：边缘厚度是外形边缘处的玻璃厚度。

### DFA：光学实体与装配计划

来自引擎对 Project 光学实体的检查：光学实体相互重叠、光路上的接触（光从一个实体进入另一个实体处没有空气间隙）、
复合单元的成员超出单元包络、其他实体进入包络。来自装配计划修订版中记录的发现项：按类别计数（碰撞、光束间隙、
接口不匹配、支撑、平台摆放、调整、未装镜架的光学件、缺失机械数据、未验证的斜向间隙、其他），以及
`plan_error_finding_count`：引擎严重级别为 `ERROR` 的所有发现项，不论代码。在 `public-screening` 中，重叠、光路
接触和计划错误（`DFA.PLAN_ERRORS`）为 `HARD`；各类别规则为 `ADVISORY` 或 `MANUAL`。计划未评估的检查会把计数扩展
为区间，因此限值 0 绝不会被静默满足。没有计划时，各计划行为 `NOT_EVALUATED` `NO_ASSEMBLY_PLAN`；属于其他 Project
的计划为 `PLAN_PROJECT_MISMATCH`。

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
  若另有方法的 U 适用则为区间。

有界的曲面数据只有在其认证的界满足时才判定谓词。拐点数在证明存在一个拐点时即不通过，只有在不可能有拐点时才通过。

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
                               "radius_tolerance": {"percent": "0.1"}},
                        "*": {"form": {"text": "3/ 2(0.5)"}}}}
  }
}
```

- 数字可以是 JSON 数字或十进制文本，按精确值读取：须为 0，或绝对值在 1e-12 到 1e12（不含）之间（否则为
  `BAD_NUMBER`）。单位必须写明：面形 PV 和 RMS 用 `nm`、`um`、`mm`，斜率误差用 `um/mm` 或 `nm/mm`。半径公差为
  `{"percent": x}` 或 `{"mm": x}`。
- `parts` 以玻璃元件的确切 ID 为键。曲面字段依次取自零件的该曲面条目、零件的 `"*"`、defaults 的 `"*"`；`null`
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
  `cad export` 的透镜规格没有斜率误差字段；其 `3/` 文本中的斜率公差不作解释。
- `text`（光圈数、波长数、ISO 10110 `3/` 标注）作为声明携带，从不解释：需要数值的指标报告
  `UNINTERPRETED_DECLARATION`。`--spec` 中的 ISO 代码文本同样如此。
- 要求文件中写出的字段会替换规格文件中同名字段的值；每个值都记录其来源。无效文件被拒绝为 `REQUIREMENTS_INVALID`，
  并列出所有问题。

## 内置档案

`public-screening` 2026.12.1 是基于公开数据的筛查，未经供应商认可。每个限值都是公开的典型能力、公开的仪器量程或
明示的筛查假设，并附出处；推导出的行（`DERIVED_SCREENING`）写明它依据的假设。它不含扩展不确定度，因此在你补充之前
`T / (2U)` 规则为 `NOT_EVALUATED`。标为 `DISABLED` 的行是没有公开来源的范围，它们不产生行，只出现在覆盖记录中。

筛查行（`SCR.*`：中心厚度、外径、半径、面形和斜率误差公差）的范围限定为 `element_shape` `ROUND`：所引出处列出的
都是圆形透镜。矩形元件的要求为 `NOT_EVALUATED` `NO_LIMIT_IN_SCOPE`，直到你依据适用于矩形零件的出处添加限值行。

限值按工艺划定范围。`PLANE` 和 `SPHERE` 默认使用 `CONVENTIONAL_POLISHING`，`CONIC` 和 `EVEN_ASPHERE` 默认使用
`CNC_ASPHERE`；`MRF_FINISHING`、`PRECISION_GLASS_MOLDING` 和 `ASPHERE_POLISH_IN` 只能通过 `--process` 使用，它对
每个测量强制使用同一工艺。金刚石车削不在这个玻璃透镜档案内。

```bash
os-optics-kit dfx profile show --format md --out profile.md
```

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
未知文件或格式错误的单元格（`TABLE_INVALID`，指明文件、行和列）。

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
| DFM | 24 | PASS | 15 | 0 | 9 |
| DFT | 6 | UNKNOWN | 4 | 1 | 1 |

所有适用的 DFM 行都通过，例如边缘厚度 1.84459 mm ≥ 1.0 mm，加工域上的偏离斜率 1.95054 µm/mm ≤ 2 µm/mm，面形 PV
700 nm ≥ 632.8 nm（精密级典型值），均在 `CNC_ASPHERE` 下。S1 的 DFT 行：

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

T / (2U) = 700 nm / 200 nm = 3.5，低于 4:1 规则。DFM 通过，而 DFT 无法用这种方法验证该规格：放宽面形公差、认定一种
更好的方法，或经评审接受较低的比值。报告中的档案此时为 `my-metrology` 1，`USER_DEFINED`，叠加在 `public-screening`
之上。两次运行都以 0 退出；加上 `--fail-on unknown` 可使其以 1 退出。
