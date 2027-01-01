# 由 Project 计算视场点

[os-optics-kit](../../README.zh-CN.md) · [English](../en/field-points.md) · 简体中文

`os-optics-kit field-points` 在固定像面上评估原生 Project 的指定视场点：视场角、物高或实际像高。
对每个视场点，它报告主光线在像面上的落点、像高和角度，给出一阶比较；按需还会用 Engine 的成像分析
给出每条谱线的子午和弧矢光学 MTF，以及按视场采样的最小值。输入 Project 不会被修改。

## 运行

```bash
os-optics-kit field-points project.json --plane image_plane --out fp \
    --angles-deg 0,5,10 --mtf-frequencies 20,40 --launch-grid 128
```

- **视场类型**：每次请求只能用一种：`--angles-deg`（ANGULAR，相对参考轴的角度，单位度）、
  `--object-heights-mm`（OBJECT_HEIGHT，仅限有限远物）或 `--image-heights-mm`（IMAGE_HEIGHT，
  像面上的实际主光线高度，通过求解得到）。同时给出两种会以 `FIELD_KIND_MIXED` 拒绝。
  `--expect-field-kind KIND` 会拒绝其他类型的请求（`FIELD_KIND_MISMATCH`）：传入 Project 文档
  所述的视场类型，角度就不会被当成高度。
- **方向**：`--azimuth-deg`（默认 0）是视场在像面 (u, v) 轴中的方向，从 +u 量向 +v。ANGULAR
  光束朝该方向转动，正光焦度镜头把它成像在同一侧；OBJECT_HEIGHT 的物点沿该方向移动，其倒立实像位于
  相反一侧。
- **参考光源**：`--source SRC` 指定位于光轴上的光源（默认取 Project 中唯一的光源）。它的发射轴即
  本次请求的光轴。默认沿用该光源的谱线。用 `--wavelengths-nm` 调换全部谱线的顺序时，每条谱线
  保留原功率。改用另一组波长时，各谱线平分总功率。若需要保持主光线波长，请用
  `--chief-ray-wavelength-nm` 指定它，默认取第一条谱线。
- **配置**：声明了配置的 Project 需要 `--configuration ID`（`CONFIGURATION_REQUIRED` 会列出可选
  的配置，不在其中的 ID 以 `CONFIGURATION_UNKNOWN` 拒绝）；所选配置用 Engine 的配置展开 Project 处理。
- **MTF 平面**。查看 `field-points.json` 的 `conditions.mtf_image_plane`。默认的
  `BEAM_NORMAL` 平面垂直于各谱线的像方光束轴，离轴时子午频率的尺度可能与探测器平面不同。
  先用 `os-optics schema imaging-request` 检查是否支持 `image_plane`。Engine 0.19 不支持该字段。
  在支持该字段的版本中，要在固定探测器平面上计算，请将 `{"image_plane": "OBSERVATION"}` 保存为 `detector.json`，
  并在计算 MTF 的命令中加入 `--imaging-request detector.json`。未请求 MTF 时该字段为 null。
- **MTF**：`--mtf-frequencies F,..`（周/毫米）在评估用 Project 上运行一次成像分析（每次调用最多
  32 个视场点）。`--launch-grid`、`--no-convergence` 和 `--imaging-request FILE`（`os-optics schema
  imaging-request` 中的其他字段）设定光瞳采样；视场、谱线、频率和主光线的穿越序号由本命令自行设定。
  成像分析是最耗时的一步：对 30 个面的 Yutong P2b 镜头，默认发射网格（64，细化到 128）下一条非偏振谱线
  在本机约需 13 分钟，而十一个视场点的几何计算只需 2 分钟。
- **文件**：`--out DIR` 须为新目录或空目录（`--overwrite` 会替换本命令写出的文件）。即使新请求不写运行或
  成像文件，`--overwrite` 也会删除先前 `field-points` 留在该目录中的运行和成像文件，因此 `mtf DIR/run`
  不会读到旧请求的结果。这些文件按先前报告或评估用 Project 的记录识别；其他文件一律保留，包括您自己的
  `run/`、`imaging.json` 以及 `DIR/run` 中的笔记。`--write-run`
  另写出评估运行 `DIR/run`，供 `os-optics-kit field`、`fans` 和 `mtf` 读取；这是一次完整运行，
  大型镜头需要数分钟。

## 多物距整镜调焦

```bash
os-optics-kit field-points objective.json --source SRC --plane sensor --out table \
    --image-heights-mm 0,1,2 --objective IRIS,L --focus-range-mm=-0.1,2 \
    --focus-distances-mm 100,1000,5000,inf --focus-shifts-mm auto,auto,auto,0 --working-f
```

例中光阑 `IRIS` 和镜头 `L` 同步移动，正值表示向物方前移。前三个物距自动求标称焦位，
无穷远按输入工程的原焦位测量。省略 `--focus-shifts-mm` 时逐距自动求焦。适用对象为沿设计
坐标系 +Z 方向的共轴旋转对称系统。`--objective` 应列出完整的前部运动组件，包括光阑。
固定平行盖片要单列为独立组件。传感器位姿不变。物距从移动后的首个光学面顶点量起，
若前方另有光阑则不计入量距基准。

自动求焦以轴上几何光斑的均方根半径为目标。引擎在实光阑上按等面积中环瞄准，
每条谱线默认 32 环，可用 `--focus-rings` 调整。各谱线按光源功率加权。
镜组后方为空气及固定平行盖片时，截距随镜组位移线性变化，半径平方的加权平均值是
位移的二次函数。求出驻点后，将该点及两侧各 `--focus-check-mm`（默认 0.001 mm）
重新追迹，验证极小值和两侧差分。发生截光、预测点超出行程或复测未通过时，该行保留
未完成状态。轴上采样无法保证机械净隙和连续瞳域通光。

`focus-table.json` 给出各物距的标称位移、均方根半径、两侧复测、行程跨度和对应的
工程与场点报告。每个物距下，所有目标像高共用同一焦位并重新瞄准。指定焦位只报告
复测值，不宣称取得极小值。逐件补偿仍由公差研究处理。

有限远物点位于零偏移高斯束腰时，几何主光线和实瞳追迹使用该物点，高斯成像网格
却发射平行光。这类工况的 `spot.basis` 标为 `GAUSSIAN_PROBE_ONLY`。若请求 MTF，
相应样本保留 `FINITE_PUPIL_REQUIRED` 原因，焦表标为未完成。
实光阑采样的均方根半径请读取 `nominal.rms_radius_mm`。

## 光圈和采样视场

`--working-f` 可用于单个工况或整个焦表。`field-points.json` 的 `working_f`
分别记录焦距与近轴入瞳直径之比，以及按像方数值孔径计算的实通工作 F 数
`1/(2 NA)`。工具在主波长上沿 ±Y 方向追迹到近轴入瞳半径的两倍，细分首个
由通到止的区间，并逐条核对轴上光线经过的表面顺序。未找到边界、采样发现通光
间断或两侧不对称时，边缘读数保留为未确认。镜头可沿设计坐标系中任意直线方向
放置，例如镜头记录常用的 +X。玻璃未给出体吸收也不影响测量，因为这里不读取功率。
焦表仍要求光轴沿设计 +Z。`field_domain.samples` 对应列出
实测物方角、实际像高和主光线入射角。`sampled_max_*` 包含扩展观测面上的采样，
`in_aperture_max_*` 限于原有有效区域。两者都只描述已测点。无穷远畸变以 `EFL tan(角度)` 为基准，分别比较
近轴焦平面的主光线投影高度（`distortion_pct`）和传感器的实际像高
（`image_plane_distortion_pct`）。两者均为带符号的百分数，后者含离焦影响。
有限远只给出放大率比较。

加入 `--efno-csv rim.csv --efno-version VERSION --prescription-sha256 DIGEST
--efno-wave-index 1 --efno-field-index 1` 可并列读取外部轴上 EFNO 数据。需指定外部处方摘要、
轴上场号和对应波长序号。序号零表示外部波长未指定。工具按物距和标称位移匹配
读数，独立工程的位移取零。各档采样、实际回读值及相邻档差值独立保留。
缺少回读时，采样标为未验证。找不到对应外部读数时，报告记录 `efno_error` 并标为
不完整，仍保留原生追迹结果。

## 方法

视场点是参考光源的一个副本：绕设计坐标系中横跨光束的轴（`参考轴 x 视场方向`）**转动**，并放置到
使其主光线（Engine 追迹的光束中心光线）穿过孔径光阑中心的位置。所有视场点都是同一个评估用 Project
中的附加光源组件；该 Project 由输入（展开后）去掉其他光源和目标得到，一次评估和一次成像调用即可
覆盖全部视场点。视场点不是配置：在镜头 Project 中，配置表示设计状态。

- **物方共轭**在系统孔径声明为 `FINITE` 且束腰偏移为零时取光源原点为物点。
  其他情况由束腰决定。束腰距光源原点在一个瑞利长度以内时，光线近乎平行出射，物在
  无穷远；束腰在上游至少十个瑞利长度处时，物是位于束腰的点物。介于两者之间会被拒绝
  （`CONJUGATE_UNDETERMINED`）。具体数值见 `conditions.conjugate`。物在无穷远时给出物高会被拒绝
  （`OBJECT_AT_INFINITY`）。
- **光线瞄准**：三条探测主光线给出近轴入瞳估计；每个视场点先让主光线通过该估计点，再修正其横向偏移
  （ANGULAR）或瞄准点（OBJECT_HEIGHT），直到主光线在光阑面上距光阑中心不超过 `--aim-tolerance-mm`
  （默认 0.001 mm）。穿越位置取自 Engine 的主光线线段，因此评估用 Project 中不会加入任何辅助元件。
  瞄准阶段的评估只追迹每个视场点的主光线谱线，并采用线偏振：主光线的路径与偏振和其他谱线无关。没有
  孔径光阑时，可用 `--pivot-mm X,Y,Z` 让视场点绕该点转动（`aim: NOT_AIMED`）；两者都没有时命令拒绝
  （`NO_APERTURE_STOP`）。
- **像高**在像面上从轴上主光线的落点量起。IMAGE_HEIGHT 请求从一阶估计出发，求解视场角（物在无穷远）
  或物高（有限远物），直到像高误差不超过 `--height-tolerance-mm`（默认 1e-4 mm）。如果求解中的主光线
  没有沿轴上主光线经过的表面到达像面，求解会退向上一个能到达的值。所求像高超出视场时求解到此为止：
  `reason` 给出主光线丢失的原因（`NO_ARRIVAL`、`CHIEF_RAY_PATH_DIFFERS`），`message` 给出达到的最大
  像高及其角度或物高。轴上视场点总会被追迹（请求中的零值，或 `FP_AXIS`）。
- **像面孔径**。省略孔径或设为 `null` 时，瞄准和评估中的像面均无边界。报告中的两个孔径字段均为
  `null`，所有落点都在有效区域内。对于有界像面，瞄准时临时放大有效区域。评估用 Project 仅在需要
  容纳视场点时才放大孔径（位姿不变，`plane.widened`）。`within_declared_aperture` 逐点说明
  声明的像面是否容纳该点。
- **追迹预算**：输入的计算预算是按它自己的光源设定的。当视场点的主光线路径需要更多时，评估用 Project
  把 `max_paths` 和 `max_trace_steps` 提高到所需的两倍（`derivation.compute_budget`），使 Engine 在追迹
  这些视场点的反射光之前先追迹全部视场点。`evaluated.execution` 是 Engine 的执行记录；若某条谱线仍因
  预算耗尽而未被追迹，会标为 `TRACE_BUDGET_EXHAUSTED`。
- **一阶比较**（`FIRST_ORDER_COMPARISON`，不是畸变数值）：物在无穷远时为 `f tan(theta)`，其中 EFL
  取自 Engine 对参考轴上元件在主光线波长处的近轴分析，并给出近轴焦点到像面的距离；有限远物时为近轴
  主光线的高度 `|chief_ray_magnification| h`，即 `A + B u`，其中 A、B 取自从物面到像面的近轴 ABCD 矩阵，
  `u` 是经过入瞳的主光线在每毫米物高下的斜率，因此在离焦的像面上同样成立。`magnification`（仅 A）只在
  物的近轴像面上与它相等；`paraxial_image_from_plane_mm` 给出近轴像到像面的距离（正值：在像面之后；
  null：在无穷远）。入瞳未知（某条探测主光线没有穿过光阑）且像面不是近轴像面时没有参考值
  （`PLANE_NOT_CONJUGATE`）。近轴分析被拒绝时，参考值为 null 并附原因。
- **MTF**：按视场点、谱线、方向和频率，经 kit 的成像读取器读出，从不插值：`value`、`status`、
  `value_kind`、`reason`、`converged`、`model_basis`。只有 `EXACT` 值（状态 `KNOWN`、已收敛、在模型
  范围内）才算得到确认。

## 读取结果

stdout 是一份紧凑的 JSON；其中的 `files`（以及焦表每行的 `fields`）是包含 `--out` 的路径，可直接从当前工作目录
打开。`field-points.json` 内的文件名则相对于它所在的目录。

`field-points.json`（模式 `os-optics-kit.field-points` v1）：

- `input`：`path`、按读入字节计算的 `sha256`、`sha256_lf`（CRLF 换成 LF 之后）、Engine 的
  `project_hash`、`engine_input_hash`、`catalog_version` 以及 `configuration_id`。
- `evaluated`：`evaluated-project.json` 及其哈希、Engine 的 `execution` 执行记录和 `derivation`
  （去掉的光源和目标、加入的光源及其位姿、`spectrum`：参考光源声明的发射光谱、副本实际采用的光谱及规则
  `REFERENCE_LINES` 或 `EQUAL_SHARES`、像面声明的孔径与评估时的孔径、计算预算）；`engine` 给出版本和
  构建号。
- `conditions`：视场类型和单位、方位角和视场方向、`requested`（按请求顺序）、共轭、参考光源的事实
  （其光轴、像面法线、其主光线的落点和光阑偏移）、主光线波长、各谱线及其功率、频率、成像请求、瞄准
  （`pupil_magnification`、`entrance_pupil_from_stop_mm`）和一阶参考。
- `points[]`：`status`（`EVALUATED`，或 `NOT_EVALUATED` 并附 `reason`：`NO_ARRIVAL`、
  `OUTSIDE_PLANE`、`STOP_NOT_REACHED`、`CHIEF_RAY_PATH_DIFFERS`、`AIM_NOT_CONVERGED`、
  `HEIGHT_NOT_REACHED`、`TRACE_BUDGET_EXHAUSTED`）、`field`（角度、物高）、`pose`、`chief_ray`（`image_point_uv_mm`、
  `image_height_mm`、`image_azimuth_deg`、相对像面法线的 `angle_deg`、`stop_offset_mm`、`aim`、
  `iterations`、`within_declared_aperture`）、`first_order`、`spot`（发射和到达的光瞳光线数及其
  RMS 半径）、`lines`（逐谱线的同类数据）以及 `mtf[]`。光斑与光斑目标一样，取所声明高斯光源的等功率光线；
  MTF 则均匀充满光阑。因此光束比光阑窄时，光斑会比 MTF 所示的小。
- `minima[]` 按频率给出：`per_line`（每个波长）和 `all_lines`，附 `field_grid`、`directions`、
  `value`、`status` 和 `limiting_sample`。只有每个采样都是 `EXACT` 时才是 `CONFIRMED`；否则为
  `UNCONFIRMED`，`value` 是精确采样中的最小值并标 `bound: UPPER`，`missing[]` 列出其余每个采样及
  原因。`metric: per_line_minimum`：逐谱线的最差值不是按光谱加权的（多光谱）MTF。
- `imaging[]`：每个成像文件、其身份信息和请求。`scope` 说明支持的范围。

退出码：0 `COMPLETED`（所有视场点都已评估，所有 MTF 采样都是精确值），2 `INCOMPLETE`（仍会写出全部
文件；没有值的 MTF 采样在标准输出的 `mtf_unavailable` 中按原因计数，并给出引擎的提示），4 拒绝，并在 stderr 输出 JSON 错误。

`CHIEF_RAY_PATH_DIFFERS` 的视场点与轴上主光线经过的表面不同（漏过某个元件，或发生反射）：它在系统
视场之外。

## 手工构造视场点的四个陷阱

参考页 `skills/optical-design/tools/field-points/traps.md`（`os-optics-kit skills show field-points traps.md`）
逐条给出症状；Engine 侧的问题见
[os-optics#87](https://github.com/JunLin615/os-optics/issues/87)。

1. **平移而非转动**：运行正常完成，像点仍在轴附近而入射角变化，或出现模型范围提示；没有任何信息说明
   视场并未生效。
2. **绕光束自身的轴转动**：四元数变了，结果却与 0° 视场相同。
3. **像面孔径裁掉光束**：该视场点没有到达记录（它出现在 `outside_active_area` 中），默认的成像请求会
   悄悄漏掉它。
4. **`readings` 使 `quantity_state` 停在 `NOT_COMPUTED`**：到达记录都在，只是像面的功率界
   （`plane_bounds`）没有计算。

## 镜头库记录

为 os-optics-lens 记录建立事实时，只绑定到提交的 Project：

| Lens | 报告 |
|---|---|
| `native_project.sha256` | `input.sha256_lf` |
| `configuration_id` | `input.configuration_id` |
| 像面（固定） | `plane.observation_id`；位姿从不改变 |
| `field.kind` | `conditions.field_kind`（作为 `--expect-field-kind` 传入） |
| `field_basis` | 由请求决定，例如沿 `--azimuth-deg` 的像圆半径的像高比例 |
| `sampled_field_fractions` | `conditions.requested` 除以该半径，顺序不变 |
| `frequency_lp_mm` | `minima[].frequency_cyc_per_mm`（数值相同） |
| 方向 | `minima[].directions` |
| `limiting_sample` | `minima[].all_lines.limiting_sample` |
| 光谱 | `conditions.wavelengths_nm` 和 `line_powers_w` |

最小值按谱线计算（`per_line_minimum`）：以光谱加权 MTF 为指标的记录有不同的条件。逐点数值由 Engine
计算，采样视场上的最小值由这些数值导出。`evaluated.derivation` 列出相对提交 Project 的全部改动。

## 验证

已用 os-optics 0.15.0 验证：

- **aspheric-lens 案例**（光阑位于五片元件之前，587.5618 nm 处 EFL 49.9967 mm）：12.5° 主光线落在
  距光轴 11.0997738 mm 处，与案例自身对准光阑的 12.5° 光源的像高相差不超过 1e-6 mm；f tan(theta)
  为 11.0840111 mm（+0.14 %）。80° 的请求漏过各元件（`CHIEF_RAY_PATH_DIFFERS`），最小值保持
  `UNCONFIRMED`。子午和弧矢 MTF 与相同请求的直接成像调用结果一致（`tests/test_field_points_engine.py`）。
- **lenslibrary-528155**（Dagor，f/8，EFL 239.8934 mm）：瞄准后的 5°、17.7° 和 26.6° 主光线分别落在
  20.98841、76.58583 和 120.25078 mm，与 f tan(theta) 相差不超过 0.11 %，像面从声明的 19.6045 mm 半径
  放大。同一 5° 光源若绕自身原点转动而不瞄准（`--pivot-mm=-100,0,0`），主光线在距光阑中心 8.91 mm
  处穿过光阑，落在 20.8662 mm（-0.58 %）：未瞄准的主光线会被误读为畸变。
- **Yutong P2b**（`--source F0W1`，在 587 nm 下沿传感器对角线取 21.635 mm 的 0 到 0.8 共十一个实际
  像高）：求解得到的视场角与记录中对准光阑的光源一致，相差不超过 2e-4°（0.1 处 6.58848°，0.8 处
  42.78214°），0.8 处主光线角为 14.4153°。

## 与已保存 P2b 证据的比较

镜头库记录的 MTF 证据（引擎 0.13.0）是加权多光谱 MTF；`field-points` 给出的是每条谱线各自的 MTF。在相同的
十一个像高、40 cycles/mm（发射网格 64，细化到 128）下：

本节比较是 os-optics 0.14.0 那次运行的历史记录。在 os-optics 0.15.0 上只重新分析了 0.8 像高
（`--chief-ray-wavelength-nm 587 --wavelengths-nm 486,587,656`）：486 nm 弧矢 0.697、子午
0.832 / 0.878 / 0.827 以及第 4 项的光阑偏移均复现。其余十个像高没有重新分析，因此全视场最小值、
精确样本数以及 0.55 和 0.6 视场的收敛结论仍是 0.14.0 的结果。

| | 数值 | 位置 |
| --- | --- | --- |
| 套件 `minima[].all_lines`（`per_line_minimum`） | 0.697，`UNCONFIRMED` 上界（66 个样本中 55 个精确） | 0.8，弧矢，486 nm |
| 记录 `mtf_field_minimum`（复 OTF 求和，权重 1、1、1） | 0.723 | 0.8，子午 |
| 套件 0.8 处子午 486 / 587 / 656 nm | 0.832 / 0.878 / 0.827 | |
| 记录 0.8 处加权子午 | 0.723 | |

两者是不同的量，不能记在对方的条件下。差别如下：

1. **量。** 逐谱线取模，对比三条谱线复 OTF 之和；逐谱线时倍率色差和 OTF 相位丢失，二者互不构成界。
2. **平面。** os-optics 0.14.0 把每条谱线的 MTF 放在垂直于其像方轴的平面上（0.8 处与传感器成 14.4°）；记录用传感器平面。
3. **参考点。** 每条谱线用自身质心；记录绕同一点合成。
4. **瞄准。** 每个点一个光源，按 587 nm 瞄准（0.8 处 486 和 656 nm 分别在距光阑中心 0.16 和 0.07 mm 处穿过）；记录对每条谱线分别瞄准。
5. **权重。** 谱线之间不加权；记录写明入射权重相等。
6. **采样与版本。** 0.55 和 0.6 视场在网格 128 下未收敛，0.6 处 486 nm 为 `PUPIL_UNDERSAMPLED`；引擎 0.14.0 对 0.13.0。
7. **核。** 0.14.0 在此数值孔径（0.22）下使用矢量 Debye 核。

指定平面上的加权 MTF 属于引擎能力，已在 [os-optics#97](https://github.com/JunLin615/os-optics/issues/97)
中提出；套件不合成逐谱线的模值。

## 在 Python 中复用

```python
from os_optics_kit import field_points

request = field_points.Request(project="project.json", plane="image_plane", kind="ANGULAR",
                               values=[0.0, 5.0, 10.0], mtf_frequencies=[20.0, 40.0])
report = field_points.run(request, "fp")
report["minima"][0]["all_lines"]
```

`field_points.minima(samples, frequencies, wavelengths, field_grid)` 以及
`os_optics_kit.field_geometry` 中的几何函数（转动位姿、共轭规则、瞄准）都可以单独使用。

相关：[os-optics#87](https://github.com/JunLin615/os-optics/issues/87)、`os-optics-kit field`、
`os-optics-kit mtf`。
