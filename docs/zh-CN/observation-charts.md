# 有限接收面上的图卡

[English](../en/observation-charts.md) · 简体中文

用 `chart_metrics` 比较光源上的图案和接收面局部窗口内的光。函数只读所选交点。记录覆盖所需范围时，
更换图卡、观察瞳或统计窗口可以复用同一次追迹。调用前自行筛选观察瞳和穿越次数。
通过镜头对角域图像成像时，可参阅[几何图像仿真](image-simulation.md)。

## 运行可编辑示例

示例包含有限光源和两层镜条。可以先查看参数和预计计算量，也可以直接测量。PNG 导出按需使用。

```sh
os-optics-kit observe example chart --out request.json
os-optics-kit observe plan request.json
os-optics-kit observe run request.json --out report.json --save crossings.json
os-optics-kit observe png report.json --layer composite --out chart.png
```

若要复用交点比较横条图案，可复制请求文件，把顶层的 `array` 字段替换为 `"artifact": "crossings.json"`，
将图卡的 `pattern` 改为 `horizontal`，再用 `--read-only` 运行副本。接收面、光学结构和采样保持相同。

## 用两个像素核对计算

下面每个像素收到一个发射样本。发射位置决定衰减系数，接收位置决定把功率计入哪个像素。

```python
from os_optics_kit.observation.charts import chart_metrics

source = {"center_mm": [0, 0, -10], "u": [1, 0, 0], "v": [0, 1, 0], "size_mm": [2, 1]}
rows = [{"origin_mm": [x, 0, -10], "u_mm": x, "v_mm": 0, "power_W": 0.5,
         "source_id": "screen", "sample_index": i, "class": "intended"}
        for i, x in enumerate([-0.5, 0.5])]
options = {"size_mm": [2, 1], "shape": [1, 2], "source": source, "maps": True,
           "pattern": "vertical", "pitch_mm": 2, "dark_fraction": 0.2,
           "layers": {"main": ["intended"]}, "black_power_W": 0.01}
chart = chart_metrics(rows, options)
assert chart["maps_W"]["composite"] == [[0.1, 0.5]]
assert chart["contrast"]["chart_white_black_ratio"] == 5
assert chart["contrast"]["field_white_black_ratio"] == 100
```

有符号线对调制度约为 0.667。这个示例假设两端局部坐标一致。需要平面镜像参考时，
可以分别提供 `source`、`board` 和 `image`。旧结果只有 `u_mm`、`v_mm` 和 `power_W` 时，
也能用 `chart_metrics(rows, {"size_mm": [2, 1], "maps": True})` 读取功率图。

将 `contrast` 设为 false 可跳过参考几何、参考图案、全白全黑比较及其余对比度估计。
光源图案仍会对记录的功率加权。同时关闭 `maps` 时，只处理交点，无需遍历全部接收像素。

## 输入与计算范围

- 选定一个接收面，以及一致的穿越规则、光路范围和观察条件。每条交点按原有 `power_W` 计入一次，
  已包含的光谱权重和分支权重沿用原值。同一发射样本可能多次穿过透明监视面。
  选择全部穿越时，每次穿越都会贡献功率。比较两个状态时要用相同口径。
- 先取得合适的全白基线。虚拟图卡在亮区乘以 1，暗区乘以 `dark_fraction`（0 到 1，默认 0）。
  给定发射位置的配光、光谱和光学交互保持不变。重加权无法补回基线中缺失的照明。
  若驱动状态会改变配光等光源特性，应对改变后的光源模型另行追迹。
- `pattern` 默认为 `white`。`white` 和 `black` 都是虚拟均匀场。空间图案使用一个光源，
  需要给出光源在设计坐标系中的中心 `center_mm` 和正交单位轴 `u`、`v`。
  窗口内每个功率为正的交点还须有真实发射位置 `origin_mm`。
  `source.size_mm` 界定参考图卡范围。结果给出这些发射点离光源平面的最大距离。
  单个点源无法采样整张图卡。
- `size_mm` 表示接收窗口宽和高，默认取 `image.size_mm`。`center_uv_mm` 默认为 [0, 0]。
  `shape` 按 [行数, 列数] 指定，默认 [32, 32]。接收面向右为 +u，向上为 +v，首行在最上方。
  像素包含 u、v 数值较小的边，窗口最外侧的像素还包含窗口上界。
- 优先使用显式给定的 `image_to_source`，即 2 × 3 的仿射矩阵乘以 [u, v, 1]，坐标单位为 mm。
  若只给出 `board.center_mm`、`board.normal` 和接收面的 `center_mm`、`u`、`v`，
  就将接收像素中心关于板面镜像，再正投影至光源平面。可查 `mapping.max_plane_mismatch_mm`，
  了解窗口四角镜像后偏离光源平面的最大距离。未给板面或仿射矩阵时，
  结果标明局部坐标相同的假设 `assumed_same_uv`。参考图案独立于实际到达的光线分布。

## 选择图案

`offset_mm` 在光源平面内平移图案，默认为 [0, 0]。
输出的 `source_roundoff_mm` 和 `edge_roundoff_mm` 分别表示坐标变换后，处理光源边界和图案边界时
采用的浮点舍入容差。

| 图案 | 减去偏移后的光源坐标 |
| --- | --- |
| `vertical`、`horizontal` | 竖条沿 v，横条沿 u。亮条从零开始，分别沿 u、v 以正值 `pitch_mm` 为周期重复。`duty` 为亮条占空比，默认 0.5。 |
| `grid`、`dots` | 横向和纵向亮条的并集，或中心位于 `pitch_mm` 整数倍处、直径为 `duty × pitch_mm` 的圆点阵列。 |
| `checkerboard` | 棋盘格边长为 `pitch_mm / 2`，原点紧邻的右上方格为亮。 |
| `split` | u ≥ 0 的一侧为亮。 |
| `mask` | 用 0 和 1 的矩形数组 `mask` 覆盖 `source.size_mm`。首行位于 +v 侧。平移后空出的部分按暗区处理。 |

## 解读结果

`power_W.baseline` 为窗口内原始功率。衰减后，`composite` 等于已有的 `main`、`ghost`、
`background` 和 `unassigned` 之和。在 `layers` 中用互不重叠的 `class` 标签列表分配主像、残像和背景。
未知路径和未分配的标签保留在 `unassigned` 中。未选择或缺少分类证据的图层功率为空，相应图像省略。
当 `layer_scope.status` 为 `partial` 时，已知分量给出所选记录中的功率下界，`unknown_power_W`
表示无法分类的部分。各层名称表示所选路径，还需查看光是否真的落到预期像区。
这些图表示接收面上的几何光功率。按观察瞳筛选后，得到相应瞳孔条件下的功率图。
预测相机成像还要考虑镜头和传感器响应。

- `chart_white_black_ratio` 为参考亮区与暗区的平均辐照度之比，辐照度单位为 W/mm²。
  计算平均值时使用相应区域的完整像素面积，包括空像素。`outside` 表示给定光源范围以外的区域。
  每个区域都报告面积、功率和收到基线功率的像素数。
- 横竖线对的 `line_pair_modulation` 等于上述两个平均值的差除以它们的和。负值表示相对参考图案发生了明暗反转。
  缩小窗口即可评价局部区域。频率向量按接收面 u、v 每像素的周期数给出。
  任一分量的绝对值超过 0.5 时，不输出调制度。单凭方波图卡的采样响应无法确定
  [MTF](mtf.md)、衍射性能或实测分辨率。
- `field_white_black_ratio` 为全白基线窗口功率除以同一窗口另测的全黑功率。
  可给出条件一致的 `black_rows` 或积分值 `black_power_W`。虚拟黑场本身不能提供这一证据。
  若声明了正值 `black_floor_W` 且黑场功率不高于该下限，只给出比值下界 `field_ratio_lower_bound`。
  缺失数据或无法分辨分母时，比值为空并给出原因。
- `sampling` 分别记录交点数量和发射样本数量。发射身份已知时，
  按 (`source_id`, `sample_index`) 跨谱线和分支去重。解释对比度前宜查看基线覆盖、
  窗口截断和结果对像素间距、采样数量的敏感度。工具不会自动加密或检验收敛。

## 按需输出图像

开启 `maps` 可取得 `maps_W`（各像素的线性功率，单位 W）与 `reference_mask`
（1 为亮、0 为暗、范围外为空）。增加的存储量与像素数成正比。
预览函数使用 Kit 的 `image` 可选依赖，返回 PNG 字节，由调用方选择是否保存。

```python
from pathlib import Path
from os_optics_kit.observation.charts import chart_png

Path("chart.png").write_bytes(chart_png(chart))
Path("ideal.png").write_bytes(chart_png(chart, "reference"))
```

可按名称选择任一功率图层。同一图卡的各层采用相同的基线峰值和 sRGB 编码。
比较多个设计时，应使用相同的像素面积和显式 `peak_W`。未收到基线功率的像素透明显示。
参考图中的透明区表示光源范围之外。
