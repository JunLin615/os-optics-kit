# 在有限接收面上比较观察窗口

[os-optics-kit](../../README.zh-CN.md) · [English](../en/observation-views.md) · 简体中文

接收面记录交点，观察者只能接纳其中一部分。瞳位未知时，可以只看方向分布。已有观察位置时，可单独检查一个窗口，
也可比较多个视点。以下操作只读取已提供的记录。修改窗口、阈值或光度归一化方式都不会发射新光线。

## 从一个接收面开始

传入同一观测面的交点，调用前自行选定接纳条件及首次、末次或全部穿越。选全部穿越时，每个交点的功率都参与统计。
功率统计要求每条记录有 `power_W`。单条几何筛选 `in_view(row, view)` 只需相应坐标或方向。
批量筛选时，用 `window(view).accepts` 一次解析窗口，再重复使用。

下面用四条合成交点做示例。左侧瞳孔的主像功率较大，右侧瞳孔的主像占比较高。第三个瞳孔检查指定范围外的侧漏。

```python
from os_optics_kit.observation.views import in_view, view_metrics, window

records = [
    {"observation_id": "image", "source_id": "panel", "sample_index": i, "sample_count": 4,
     "u_mm": x, "v_mm": 0, "direction_u": 0, "direction_v": 0, "direction_n": 1,
     "wavelength_nm": 500, "power_W": watts, "class": label}
    for i, (x, watts, label) in enumerate([(-1, 2e-6, "signal"), (-1, 1e-6, "other"),
                                         (1, 1e-6, "signal"), (3, 1e-6, "other")])
]
eye = {"kind": "pupil", "coordinates": "local", "center_mm": [-1, 0, 40],
       "normal": [0, 0, -1], "diameter_mm": 1}
assert in_view(records[0], eye)
accept = window(eye).accepts
assert len([r for r in records if accept(r)]) == 2
settings = {
    "views": [{"id": "left", **eye}, {"id": "right", **eye, "center_mm": [1, 0, 40]},
              {"id": "side", **eye, "center_mm": [3, 0, 40], "region": "outside"}],
    "main_classes": ["signal"], "min_power_W": 1.5e-6, "half_sample": True,
}
result = view_metrics(records, settings)
assert result["summary"]["weakest_id"] == "right"
assert result["summary"]["coverage"] == 0.5
assert result["summary"]["outside_max_power_W"] == 1e-6
```

## 定义观察几何

`coordinates` 默认为 `"world"`，即 DESIGN 坐标。选 `"local"` 时，坐标轴按接收面的 `(u, v, normal)` 排列。
单条记录可以给出世界坐标 `point_mm`、`direction`，也可以给出局部 `u_mm`、`v_mm`、`direction_u`、
`direction_v`、`direction_n`。坐标转换需提供 `frame`，其中包含 `center_mm` 和两两正交的单位向量
`u`、`v`、`normal`。如给出 `id`，须与所选接收面一致。某一视点缺少坐标依据时，其余结果仍可读取。
单条筛选无法判定时会报错。

| `kind` | 选择范围及所需几何量 |
| --- | --- |
| `all` | 保留已选交点。`view_metrics(rows)` 默认采用该方式。 |
| `cone` | 传播方向与 `axis` 的夹角不大于 `half_angle_deg`。半角可取 0° 至 180°。 |
| `slopes` | 对带符号斜率 `dx/dz` 和 `dy/dz` 设置闭区间 `bounds = [min_xz, min_yz, max_xz, max_yz]`。`side` 默认 `positive`，即 dz > 0。选 `negative` 时要求 dz < 0。 |
| `pupil` | 圆形入瞳，指定中心 `center_mm`、直径 `diameter_mm`（大于零）和指向被观察物的法向 `normal`。光线需沿传播方向在正距离处与正面相交。 |
| `camera` | 圆形入瞳加理想圆形视场限制。`half_angle_deg` 限定传播方向与**瞳面法向反向**的最大夹角，范围 0° 至 90°。 |

需要角带时，在 `cone` 中设置 `inner_half_angle_deg`。省略或设为零时保留整锥。正内半角必须小于外半角。
例如，给 30° 视锥加上 `"inner_half_angle_deg": 10`，可直接选取 (10°, 30°]。再配合相同有向轴的 10° 闭锥，
每个交点恰好计入一次。两条边界都使用 8 × ulp(1) 弧度（约 1.8 × 10⁻¹⁵ rad）的角度容差。
共用边界容差内的交点归入较小的视锥。角带窄到无法在该精度下分辨时会报错。

光度计算取同轴内外锥的立体角之差和绝对投影立体角之差。解析式直接使用角带宽度，以减小相消误差。
每个角带按自身接纳功率和几何扩展量计算亮度。合并同一区域的互斥角带时，按几何扩展量加权平均亮度。
相同设置下的重复测量则对各次估计值取平均。若上游角度筛选已去掉所需角带的一部分，即使剩余光线
全都落在角带内，覆盖仍然受限。

瞳孔和相机使用无遮挡的直线延长，得到虚拟自由空间观察结果。解释为实际观察前，需要确认中间光路畅通。
若记录表明该光线被接收面吸收，工具会阻止继续投影。此近似未模拟镜头像差、传感器响应、人眼调节、中间反射和光阑。

每个视点可以有独立 `id`，并指定 `region` 为范围内 `inside`（默认）或范围外 `outside`。
可选闭区间 `region_mm: [u_min, v_min, u_max, v_max]` 始终使用接收面局部坐标。
单个视点中的 `frame` 或 `region_mm` 会替换相应的公共默认值。
若只需方向分布，传入 `{"views": [], "direction_bins": [12, 24]}`。该分布使用公共空间窗口。
`directions.occupied` 仅列非空格的零基索引和带权统计。极角从法向起算，范围 0° 至 180°。
方位角由 u 向 v 增加，范围 0° 至 360°。两极的方位角约定为零，极点判断与零半角轴向圆锥采用相同的舍入容差。
输出中的格宽单位为度。

## 解读结果

- `crossings` 统计交点条数。`samples` 按 `(source_id, sample_index)` 去重，同一发射点的多谱线和多分支合计一次。
  `effective_samples` 表示功率在各发射样本上的集中程度。两个计数都不能证明统计独立性。缺身份信息时，相应计数为空。
  独立的散射源各有自己的发射序列。`sequence_sources` 将序列键映射到光源 ID。提供样本数和比较重复试验时，
  请将这些键复制到 `sample_counts` 和 `seeds`。普通光源以 ID 为键，若开头是 `@` 则重复一次转义。
  散射序列键以 `@[` 开始，包含光源、表面、父分支、谱线索引和原记录的行序号。
- `power_W` 按记录中已有的谱权和分支权重累加一次。`input_share` 的分母为该接收面全部输入行的功率。
  各个窗口可能重叠，因此分开报告。
- 用 `main_classes` 指定哪些已分类路径贡献主像，并结合用户目的选择空间和方向窗口。单凭反射次数无法判定像质。
  `main_power_W` 给出主像绝对功率，`main_share` 给出它占窗口总功率的比例。
  路径历史不全时，`unknown_power_W` 和 `main_bounds_W` 分别给出未知分类功率和主像上下限。
  该区间只覆盖已有记录，未计入未追踪散射或被截断的分支。`sampled_zero` 表示本次取样的功率为零。
- 指定主类时，摘要按主像功率比较，否则按总功率比较。摘要给出区内最弱视点和最小值与最大值之比。
  只有指定了 `min_power_W`，才计算达到或超过阈值的覆盖比例。若某个区内视点缺少功率值，这些区内统计保留为空。
  `outside_max_power_W` 取区外各点的最大**总**泄漏功率。结论只适用于所列的离散视点。

## 逐窗判断证据是否充分

每个窗口都返回 `quality`。`decision_supported` 对应窗口总功率，`main_decision_supported` 对应已选主类。
`issues` 与 `main_issues` 分别说明限制。例如，同一次发射即使有十多条谱线，也无法反映发射样本间的波动。
未观察到功率、缺发射身份、只有一个发射样本贡献功率、采样中断或观测覆盖不完整，都可能让阈值判断保持未决。
样本数量较多也不能单独证明收敛。即使面积平均或角度平均缺少依据，仍可读取已记录的功率和计数。
空窗和超出已知覆盖范围的窗口不提供光度估计。

观察工具会传入上游选择条件。直接调用 Python 时，请先完成筛选，再在 `options` 中说明已应用的限制。
这些字段只描述证据范围，不执行筛选。仅保留接收面有效区和接纳角内的记录时设 `counted_only: true`。
若已裁切空间或方向范围，可用 `selection_region_mm` 或 `selection_view` 说明。
只取未接纳交点时设 `selection_unaccepted: true`。接收面 `frame` 可包含 `aperture` 与 `acceptance_half_angle_deg`。
未提供上游限制时，无法从剩余交点反推出缺失范围。

`summary.quality.inside_decision_supported` 与区内摘要采用相同的功率口径。
`outside_decision_supported` 和 `outside_main_decision_supported` 分别对应区外总功率与主类功率的最大值。
每个标记只检查本组所有视点。侧向视点采样不足时，仍可单独使用有充分依据的中心视点结果。

## 按需计算辐射量和光度量

用 `photometry: {}` 计算辐射量。下例的光效仅用于展示接口。

```python
from os_optics_kit.observation.views import view_metrics

ray = {"u_mm": 0, "v_mm": 0, "direction_u": 0, "direction_v": 0, "direction_n": 1,
       "wavelength_nm": 500, "power_W": 1e-6}
params = {
    "region_mm": [-1, -1, 1, 1],
    "views": [{"kind": "cone", "coordinates": "local", "axis": [0, 0, 1], "half_angle_deg": 30}],
    "photometry": {"efficacy_lm_W": {"500": 200}, "calibration": "illustrative response"},
}
photo = view_metrics([ray], params)["views"][0]["photometry"]
assert photo["irradiance_W_m2"] == 0.25
assert 63.6 < photo["luminance_cd_m2"] < 63.7
```

空间分母为 `region_mm` 对应的名义面积 A，换算为 m²。应选择记录有效覆盖的区域。
窗口内辐照度为接纳功率除以 A。辐亮度采用几何扩展量 G = ∫∫ |n · d| dΩ dA，其中 n 为接收面单位法向，
d 为单位传播方向。绝对值允许计算任意一侧的穿越。若要看单侧辐亮度，应同时限定输入和方向窗的朝向。
输出几何量包括平均立体角、平均投影立体角 G/A、等效投影面积 G/Ω 和单位为 m² sr 的 G。
圆锥采用解析积分，斜率矩形按球面多边形计算。
瞳孔或相机需要显式指定 `photometry.quadrature` 为 `[n, r, a]`。使用 n × n 个接收面网格、
r 个等面积瞳环，每环分 a 个扇区，按中点积分，计算量正比于 n²ra。
如需查看积分敏感性，可另行加密，工具不会自动扩算。

可选的 `efficacy_lm_W` 表将每条有贡献的波长（nm）映射到对应的
[光效](https://cie.co.at/eilv/730)（lm/W）。`power_W` 已含谱权。
各谱线的瓦数乘光效后相加得到光通量估计值，再除以 G 得到窗口平均[亮度](https://www.cie.co.at/eilvterm/17-21-050)估计值（cd/m²）。
缺谱线权重或观察几何时，依赖这些数据的字段保留为空。`calibration` 记录调用方提供的标定说明。
绝对估计值取决于光源尺度、光谱响应、光路模型、探测器覆盖和采样，计算本身不能完成硬件标定。

## 按需比较采样结果

`half_sample: true` 将全样本功率与每个源前半序列功率的两倍比较。需要从记录或按光源 ID 指定的
`sample_counts` 取得预设的偶数发射量。两者偶然接近也可能产生很小的差值，不能据此给出置信区间或断言收敛。

需要根据采样情况判断结果能否用于决策时，在单个 `views` 检查的 `options` 中设置 `sampling_policy`，
或将它放在传给 `view_metrics` 的选项中。以下数值仅作示例，每项可单独使用、组合使用或省略。

```json
{
  "sampling_policy": {
    "min_samples": 10,
    "min_effective_samples": 8,
    "max_half_relative_difference": 0.1
  }
}
```

各项都允许恰好达到阈值。`min_samples` 是窗口内去重后的最少发射样本数，取非负整数。
`min_effective_samples` 采用功率加权有效样本数，即各发射样本功率之和的平方除以各功率的平方和。
`max_half_relative_difference` 将分半估计与全样本功率之差的绝对值除以同一窗口、同一组样本的全样本功率。
后两项取非负有限数。设置相对差上限时默认启用 `half_sample`。若显式设为 `false`、缺少序列信息或
全样本功率为零，该项保持未决。只设样本数下限无需计算分半结果。

`quality.sampling_policy.total` 对应窗口总功率，指定 `main_classes` 时另有 `quality.sampling_policy.main`
对应主像。每项报告阈值 `threshold`、实测值 `value` 和状态 `state`（`met`、`missed` 或 `undecided`），
缺少实测值时用 `reason` 说明原因。例如，主像样本数为 3、分半相对差为 1 时，样本数和相对差均未达到示例要求。
未达到要求或无法判断时，保留估计值和计数，相关量的阈值判断保持未决，搜索默认不使用该量排名。
使用主像占比 `main_share` 判定时，主像功率和总功率都需有充分依据。计数和其他有充分依据的视点仍可使用。
即使满足这些采样要求，判定仍需符合原有的覆盖范围和证据条件。

若已分别执行多次随机化采样，可将保存的结果传入 `compare_repeats`。下例用合成值说明接口。

```python
from os_optics_kit.observation.views import compare_repeats, view_metrics

runs = []
for seed, watts in [(7, 1e-6), (8, 2e-6), (9, 3e-6)]:
    sample = {"observation_id": "image", "source_id": "s", "sample_index": 0,
              "sample_count": 64, "power_W": watts}
    runs.append({"condition_id": "illustration-A", "seeds": {"s": seed}, "sample_counts": {"s": 64},
                 "result": view_metrics([sample])})
comparison = compare_repeats(runs)
assert comparison["repeat_count"] == 3
assert abs(comparison["views"][0]["relative_sd"] - 0.5) < 1e-12
```

只有在确认除随机种子外的模型、几何、发射光谱和功率、采样方案、接收面、穿越规则及筛选条件都一致后，
才使用相同的 `condition_id`。比较工具会核对已声明的身份、各光源发射样本数、不同次运行的种子是否重复、
接收面和观察窗口设置，以及相关光度参数。单凭这些记录无法核验随机种子的产生过程。
`metric` 默认 `power_W`，也可选 `input_share`、`main_power_W`、`main_share` 或光度结果中的
`main_luminance_cd_m2` 等字段。输出保留各次原值，样本标准差的分母采用 n − 1。
相对标准差以均值绝对值为分母。某个视点的数据有缺失时，该视点的汇总保留为空。
只有确认各次独立随机化时才设 `independent: true`。输出的离散度描述不同运行间的波动，
不假定各谱线独立，也不能据此推断样机公差。

同时核对多种量时，将 `options.metric` 换成 `options.metrics` 数组，如
`["luminous_flux_lm","main_luminous_flux_lm","main_luminance_cd_m2"]`。
每种量的逐视点结果见 `metrics[量名]`。同一光源重复仿真多次，光通量和亮度都取各次结果的平均值。
明确声明独立随机化后，均值的标准误 `standard_error` 为样本标准差除以 √n。
要估算整幅画面的标准误，先在每次仿真中分别对整幅画面求值。网格之间可能相关，
只调整分格时，同一画面总量及其跨次波动应保持一致。
