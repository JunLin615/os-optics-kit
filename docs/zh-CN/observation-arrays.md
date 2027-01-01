# 有限镜阵列与离轴接收面

[os-optics-kit](../../README.zh-CN.md) · [English](../en/observation-arrays.md) · 简体中文

按问题选择所需操作。下表四个 Python 接口都可以在未导入引擎时使用。
示例中的尺寸和功率仅供演示，不能据此预测特定实物的表现。

| 问题 | 操作 | 输出 |
| --- | --- | --- |
| 屏幕应放在哪里？ | `array_frames(spec)` | 位姿、有向法向、四角和几何参考 |
| 可能要编译多少个单元？ | `array_estimate(spec)` | 不遍历单元即可给出裁切前的数量上界 |
| 如何从完整输入开始尝试？ | `array_example("layers")` 或 `array_example("channels")` | 一份新的、可编辑的输入 |
| 如何建立有限光学面并标记身份？ | `build_array(spec)` | 原生 Project，以及独立的身份和几何映射 |

运行 `os-optics-kit observe example layers --out request.json`，可以得到含可编辑测量选项的请求。
在新目录中运行 `os-optics-kit observe build request.json --out project.json --map surfaces.json`，
只写入工程和映射。此构建命令也可直接读取请求中 `array` 的内容。构建不发起追迹、不设置性能阈值，后续测量可独立选择。

## 摆放平板和发光屏

长度单位为 mm，角度单位为度。下面的屏幕水平、平板倾斜，屏幕中心的几何镜像在 (20, 0, 0) mm。
此时不需要阵列细节、波长、观察位置或焦距。

```python
from os_optics_kit.observation.arrays import array_frames

frames = array_frames({
    "board": {"center_mm": [0, 0, 0], "normal": [1, 0, 1], "up": [0, 1, 0]},
    "source": {"center_mm": [0, 0, -20], "normal": [0, 0, 1], "up": [0, 1, 0], "size_mm": [8, 6]},
})
print(frames["reference"]["center_mm"], frames["reference"]["corners_mm"])
```

每个面都给出实验室坐标下的中心 `center_mm`、单位法向 `normal`、横轴 `u` 和竖轴 `v`，满足
`u × v = normal`。可给法向和可选的向上方向 `up`，也可直接给 `quaternion_wxyz`。向上方向会投影到面内。
平板默认位于原点，法向 +Z，向上为 +Y。光源默认朝向板中心，以板的 +v 为向上方向。
若倾斜平板时要保持屏幕不动，请同时指定屏幕的法向和向上方向。`size_mm` 为全宽、全高。
四角依次为 (−u,−v)、(+u,−v)、(+u,+v)、(−u,+v)。

设物点为 p，板面上有点 q，单位法向为 n，则几何参考为 p′ = p − 2n[n·(p−q)]。
屏幕的两个切向分别作镜像，再取叉乘得到参考面法向。其他点可单独调用 `mirror_point(p, board)`。
有限厚度、层距、裁切都会影响实际像位。可用独立的 `image` 对象指定接收面位姿或尺寸。默认使用几何镜像位姿，
每个方向的接收范围取光源和板上对应尺寸的较大值。将 `image` 设为 JSON `null` 可省略接收面，保留几何参考。
对比四角沿板法向的投影范围 `board_z_range_mm` 和建模后平板的轴向范围 `z_range_mm`，可以发现可能伸进器件的窗口。

顶层 `transform` 对各面、单元和挡片一起作刚体变换。先用 `quaternion_wxyz` 绕实验室原点主动旋转，
再按 `position_mm` 平移。顶层 `azimuth_deg` 只绕板法向旋转阵列，遵循右手定则，接收面保持原位。
构建前即可在 `frames.board.lattice` 查看各镜组的标称朝向和两面作用。

## 选择光学结构

### 各自独立的平行镜条层

```python
from os_optics_kit.observation.arrays import array_example, build_array

spec = array_example("layers")
spec.update(order="YX", azimuth_deg=15, reflectance=[0.91, 0.95])
spec["overrides"] = {"X[3]": {"width_mm": 0.04, "back_reflectance": 0.2}}
model = build_array(spec)
print(model["group_planes"]["X"], model["frames"]["image"])
print(model["members"]["X[3]"]["surface_ids"])
```

正交双层的简写中，`counts` 依次为 X 和 Y 两组的镜条数。`pitch_mm`、`depth_mm`、`length_mm`、
`width_mm` 可以给一个共用数值，也可给 X 和 Y 两个值。节距沿相邻镜条的排布方向测量，
深度沿板法向，长度沿镜条长边。默认长度为另一组的条数乘以节距。`offset_mm` 的两个分量分别沿两组的节距方向平移。
阵列由板自身的矩形边界裁切。未给 `board.size_mm` 时，默认板尺寸等于旋转前两个方向的条数分别乘以节距。

给有向中心距 `separation_mm = d` 时，X、Y 两层的中心分别位于板坐标 z = −d/2 和 +d/2。
也可给轴向净间隔 `gap_mm`。对非负的层距或间隔，可用 `order` 选择 `XY` 或 `YX`。
`width_mm` 为正时，镜条有独立的正反面，端面和上下表面吸光。宽度默认为零，表示一个理想薄面。
仅对该薄面，原生绘图包围盒的宽度取节距和深度中较小值的 1%。

不规则叠层可以给 `board.size_mm` 和显式 `layers` 列表。每组可分别指定相对于阵列的方位角、中心高度
`z_mm` 和长度。长度默认取板对角线。该接口也接受单组镜条。下例仅建几何，未添加发光屏或观测面。

```python
from os_optics_kit.observation.arrays import build_array

model = build_array({
    "kind": "layers", "board": {"size_mm": [12, 8]},
    "layers": [
        {"id": "A", "count": 9, "pitch_mm": 1, "depth_mm": 0.4, "width_mm": 0.03, "z_mm": -0.5},
        {"id": "B", "count": 7, "pitch_mm": 1, "depth_mm": 0.5, "z_mm": 0.5,
         "azimuth_deg": 70, "reflectance": 0.2, "transmittance": 0.7},
    ],
})
print(model["groups"].keys(), model["estimate"]["clipped_count"])
```

### 同一载板内的通孔

```python
from os_optics_kit.observation.arrays import array_estimate, array_example, build_array

print(array_estimate({"kind": "channels", "counts": [39, 44]}))
spec = array_example("channels")
spec["overrides"] = {"C[2,3]": {"opening_mm": [0.6, 0.5], "opening_offset_mm": [0.02, 0.01]}}
model = build_array(spec)
cell = model["members"]["C[2,3]"]
for sid, face in zip(cell["surface_ids"], model["face_sets"][cell["face_set_id"]]):
    print(sid, face["role"], face["normal"], face["positive"])
```

给出 `counts`、`pitch_mm`、`opening_mm` 和共用的 `depth_mm`。`offset_mm` 平移整个网格，
`opening_offset_mm` 在单元内平移净孔。净孔须严格位于单元内部。
零厚度黑色入口膜和出口膜覆盖到节距边界，包括分块接缝。净孔和镜壁长度由板边界裁切，裁切后按真实多边形计算面积。
原生绘图包围盒定位孔壁，分块包围盒覆盖遮光膜。绘图包围盒用于布局，机械间隙检查还需要载板的实体模型。

外露边缘默认吸光。可用 `seal_edges=false` 省略封边。切到角落时，单个单元可能超过原生 16 面的上限，
多出的黑色边段用有限吸收挡片表示。受影响的单元会列出 `edge_baffle_ids`，挡片总数见 `estimate.extra_edge_baffles`。

### 镜面侧别、响应和单元身份

镜组的 +u 沿节距编号递增方向。正面法向为 −u，反面法向为 +u。
在通孔中，这两个名称分别指净孔正向边和负向边上的壁，均朝向孔内空气。
在有宽度的镜条中，它们指两个外表面。在理想薄面中，它们指同一个平面的两个入射侧。

* `reflectance`、`transmittance`、`back_reflectance`、`back_transmittance` 都是相对于入射功率的比例。
  双层简写和通孔构型中可分别给 X、Y 两个值。余量 1 − R − T 计入吸收。R = 1 为理想反射，
  R = T = 0 为黑色吸光面。显式给正的 T 时，R 默认取零。
* 正面默认为理想反射，通孔的对壁默认为吸光。镜条的反面默认沿用正面，单独指定时使用指定值。
  透射薄面用一组互易的 R、T。有宽度的镜条包含两个界面。单侧反射镜从未镀反射面的背侧入射时会阻光。
  映射中的 `positive` 和 `negative` 相对于实际表面法向。
* 模型采用空气中的几何光学面，功率比例不随入射角和偏振变化。对折射、全内反射、色散、偏振、衍射或散射，
  可按需求另行建模。用 `valid_band_nm` [短波端, 长波端] 指定声明波段。示例覆盖 400–700 nm。
  未明确给波段时，构建器会将该演示波段扩展至覆盖输入的源谱线。
* 在 `overrides` 中使用从零开始的逻辑编号，例如 `X[3]`、`A[0]`、`C[列,行]`。
  镜条可覆盖宽度、长度、深度、错位、高度和面响应，通孔可覆盖净孔尺寸、净孔错位和面响应。
  每个覆盖值替换该单元的相应参数。
* `groups` 将每组映射到引擎物理面 ID，不含黑色上下表面和封边。
  分块改变后 `members` 的逻辑编号稳定。按顺序将 `surface_ids` 对应到同一单元的 `face_sets` 条目。
  `center_offset_mm` 是从该单元中心到面中心的实验室坐标向量。重新分块可能改变原生 ID，请使用随同一工程保存的映射。

## 设置光源和接收面

可选的 `source` 默认编号为 `SRC`。省略 `size_mm` 时，用边长 0.0001 mm 的小方形近似物点。
默认采用 550 nm、0.001 W、正面半球朗伯发射、1024 个样本、种子 0。
`sample_count` 在 16 至 65536 之间取 2 的整数次幂。多谱线时，用 `spectral_lines` 代替单谱线的波长和功率，
其中至少有两组不同波长的 `wavelength_nm` 和 `power_w`。不同波长共享发射样本，各自具有对应功率。

`angular_law` 支持 `LAMBERTIAN`、`ISOTROPIC`、`COLLIMATED`、`UNIFORM_CONE`（另给 `cone_half_angle_deg`）
和 `COSINE_POWER`（另给 `cosine_power_exponent`）。选择锥形发射会改变配光，功率指该锥内的总功率。
可用非负的 `values` 数组指定分格恒定的相对强度，行列数各自不超过 256。行从负 v 端开始，列从负 u 端开始。
`additional_sources` 中可添加有独立 `id` 的物点探针或屏幕。主光源定义默认几何参考，
`source_frames` 按编号列出所有发光面。

接收面默认编号为 `IMG`。可在 `monitors` 中增加独立观测面，给出 `id`、`center_mm`，并可选方向、尺寸、
`acceptance_half_angle_deg` 和 `absorbing`。省略尺寸的观测面无限大。
`baffles` 中的挡片必须给有限尺寸，在有效区内吸光。多个非吸收面的重复穿越功率不能直接相加当作独立能量。
`targets` 和 `compute_budget` 可选，沿用原生字段。

## 估算成本和保留依据

每个原生成员阵列最多 256 个单元，可用 `tile_limit` 减少每块的上限。
单元差异和边缘裁切可能需要更多分块。构建后的 `estimate` 包含请求数、裁切数、舍弃数、通孔净面积、
物理面数、待检查的实体对数量和各谱线合计发射数。交点存储估算按每条发射线每面穿越一次计算，
不含场景、实体检查、分支、历史及对象开销。耗时和峰值内存取决于几何与引擎版本，可用局部小样估算预算。
请同时保留原始参数、工程、映射和所选证据。构建成功只表明工程已经生成。
