# 有限物点的像位、展宽和分轴焦面

[os-optics-kit](../../README.zh-CN.md) · [English](../en/finite-imaging.md) · 简体中文

这些几何函数可单独使用。每次传入**一个接收面**的交点即可，也可直接读取已保存的记录。
函数不会启动追迹、请求完整结果或修改输入。先按任务选择接纳条件、重复穿越的计数规则、光路类别和观察范围。
函数会计入所传记录在可选窗口内的全部穿越。中心镜头的光学分析另见[视场点](field-points.md)。

## 两条光线的例子

两条等功率光线穿过 z = 4 mm 的接收面，理论目标为物点相对于平板的镜像。
实测质心与目标的横向投影重合，目标沿法向仍在接收面前方 2 mm。
两个横向方向的最小目标误差分别出现在 z = 5 mm 和 z = 7 mm。

```python
from os_optics_kit.observation.imaging import focus_scan, mirror_point, spot_metrics

board = {"center_mm": [0, 0, 0], "normal": [0, 0, 1]}
frame = {"id": "image", "center_mm": [0, 0, 4], "normal": [0, 0, 1],
         "u": [1, 0, 0], "v": [0, 1, 0]}
origin = [3, -2, -6]
assert mirror_point(origin, board) == [3, -2, 6]
rows = [
    {"observation_id": "image", "source_id": "P", "sample_index": i, "origin_mm": origin,
     "u_mm": 3 - s / 2, "v_mm": -2 - 3 * s, "power_W": 0.5,
     "direction_u": s / 3, "direction_v": 2 * s / 3, "direction_n": 2 / 3}
    for i, s in enumerate([-1, 1])
]
options = {"frame": frame, "board": board}
spot = spot_metrics(rows, options)["fields"][0]
assert spot["bias_uv_mm"] == [0, 0] and spot["target_normal_mean_mm"] == 2
fit = focus_scan(rows, {**options, "range_mm": [0, 4], "offsets_mm": [1, 2, 3]})["fields"][0]
assert fit["best_target_offset_uv_mm"] == [1, 3]
print(fit["best_target_plane_centers_mm"])
```

## 选择参考位置

- `mirror_point(p, board)` 取板上点 `q = center_mm`，将输入的非零法向 `normal` 归一化为 n，
  计算世界坐标中的 p′ = p − 2n[n·(p−q)]，单位 mm。它给出几何预测，有限器件的真实像位可与之偏离。
- 共用目标可填接收面局部坐标 `target_uv_mm` 或世界坐标 `target_mm`。
  若要逐光源设置目标，使用 `targets`，例如 `{"P": [3, -2], "Q": [0, 0, 6]}`。
  二维数组给局部坐标，三维数组给世界坐标。表中未收到交点的光源会标为 `no_crossings`。
- 提供 `board` 可计算**每个**已记录发射位置 `origin_mm` 的镜像。自定义映射可为每条记录单独提供
  `target_mm` 或 `target_uv_mm`，并省略整体目标选项。若同时指定，整体选项优先。无需任何映射即可评价质心。
  将 `board` 设为 `null` 可关闭自动传入的镜像参考面。
- 世界坐标需要接收面的实际 `frame`，含中心及三条正交单位轴，格式见上例。
  若填写 `id`，须与观测面一致。法向规定焦面搜索的正向。

## 解读各视场

`spot_metrics(rows)` 只需局部坐标 `u_mm`、`v_mm` 和非负的 `power_W`。
结果 `fields` 按光源 `source_id` 和可选的 `field_id` 分组。
选择 `group_by_origin: true` 会按发射点的精确坐标再细分。`samples` 按组内已有的发射样本编号去重。
谱线和分支可增加穿越次数，仍共享原有发射样本。样本编号有缺失时，数量未知。
判断光斑很窄之前，请结合样本量解读。

| 输出 | 含义 |
| --- | --- |
| `centroid_uv_mm`、`sigma_uv_mm` | 按功率加权的质心和 u、v 两方向的总体标准差。 |
| `bias_uv_mm`、`target_rms_uv_mm` | 逐方向计算交点减目标投影的有符号均值和均方根。 |
| `centroid_radius_mm`、`target_radius_mm` | 围绕质心或逐条目标，覆盖指定功率份额的最小横向半径。`fraction` 可取 (0, 1]，默认 0.8，此时另给 `centroid_r80_mm` 和 `target_r80_mm`。 |
| `target_normal_mean_mm`、`target_normal_rms_mm` | 世界目标点相对接收面沿法向的有符号均值和均方根。`target_3d_rms_mm` 同时计入法向分量和两个横向误差。 |
| `distortion_fraction` | 目标投影唯一时，质心半径除以理想半径再减一。两者相对 `distortion_center_uv_mm` 计算，默认 [0, 0]。理想半径为零时无定义。 |

半径按距离由小到大累计原始记录的正功率。累计量和总量使用相同的精确二进制单位，求出占比后才舍入到请求比例的浮点精度。
达到阈值时取该条记录的半径，不插值。例如半径为 1、2、3 mm，功率为 1、7、2 mW，则 R80 为 2 mm。
要求 100% 时纳入所有正功率光线，即使最远一条功率极小。

仅需均值、展宽等统计量时，将 `fraction` 设为 `null`（Python 中为 `None`）可跳过半径排序，耗时随记录数线性增长。

`kind` 描述记录中有正功率的发射点。若来自多个位置，则标为 `extended`。
这时整体展宽包含物体本身的尺寸，逐条映射误差反映像位与预期的偏差。
点扩散函数需要单一物点和充分的角度采样。单靠这些几何量无法确认 MTF、衍射、散射、仪器分辨率或可分辨的线对数。

可选 `window_mm` 指含边界的矩形 [u_min, v_min, u_max, v_max]。
`window_excluded_W` 和 `window_excluded_fraction` 以裁切前传入的该组记录为范围。
从未被有限接收面记录的功率仍未知。无交点或无功率时，展宽为空。
有正功率交点缺少映射时，`unmapped_W` 保留缺失部分的权重，目标指标留空。

## 在有限范围内搜索焦面

`focus_scan` 使用递增区间 `range_mm`，表示沿接收面法向的有符号位移 z。
位移后 u 坐标为 u + z·direction_u/direction_n，v 同理。
若缺局部方向，可由世界方向 `direction` 和接收面坐标系计算。方向缺失或光线平行于接收面时，该组无法拟合。

每个方向分别在闭区间内最小化功率加权的误差平方和。
`best_target_offset_uv_mm` 按各交点到目标投影的误差求最优位置。
`best_centroid_offset_uv_mm` 按相对于移动质心的展宽求最优位置。
区间端点的解会标明。目标函数恒定时没有唯一最优解，返回空位移。只有明确指定 `offsets_mm` 才会输出相应的曲线采样点。
需要加密时可再指定一组位移。

直线外推假定空间均匀且参与计算的样本固定。若提供窗口，每个指定位置的
`outside_window_W` 给出原先在窗口内而移动后将落到窗口外的功率。
确认新进入的光线、途经其他元件、再次截光或渐晕情况，需要实际追迹。
