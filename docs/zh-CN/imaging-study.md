# 在同一探测器平面上检查配对装配样本

[os-optics-kit](../../README.zh-CN.md) · [English](../en/imaging-study.md) · 简体中文

`study imaging` 在[研究流程](studies.md)中提供可选的文件接口。Kit 保留原生 Project，
生成配对的装配样本，检查引擎回执，应用调用方给定的限值。光线、衍射、透过率和出瞳投影由
Engine 计算。快速读数、光斑半径和逐谱线按各自直流分量归一化的旧版 MTF 都不能证明共面验收通过。

## 单独使用一项操作

每项操作只需要自己的设置。单次测量用下面这份配置即可，保存为 `run-bench/bench.json`。其中没有批次、网格、
通过数或限值，按给定的 128 个光瞳采样直接测量。示例 Project 没有透过率数据，因此不计玻璃体损耗。

```json
{"schema": "os-optics-kit.imaging-task.v1", "task": "bench", "wavelengths_nm": [486.13, 587.56, 656.27],
 "incident_weights": [0.25, 0.5, 0.25], "chief_nm": 587.56, "field_radii": [0, 1], "azimuths_deg": [0, 90],
 "image_sign": 1, "pupil_samples": [128], "f0_mm": 22.27, "height_mm": 2, "frequency_cyc_per_mm": 50,
 "losses": {"interfaces": true, "bulk": false}}
```

```sh
os-optics-kit study imaging import docs/farema/optics/probe.json --profiles run-bench/bench.json \
  --out run-bench/design.json
os-optics-kit study imaging assemble run-bench/design.json --out run-bench/lens.json
os-optics-kit study imaging request run-bench/lens.json --samples 128 --producer run-bench/producer.json \
  --out run-bench/request.json
os-optics-kit study imaging evaluate run-bench/lens.json --producer run-bench/producer.json \
  --receipts run-bench/receipts --out run-bench/reading.json
os-optics-kit study imaging focus run-bench/lens.json --shifts-mm -0.08 0.011 0.05 \
  --producer run-bench/producer.json --receipts run-bench/receipts --out run-bench/focus.json
os-optics-kit study imaging agreement run-bench/reading.json run-bench/denser.json --mtf-tolerance 0.005 \
  --illumination-tolerance 0.01 --out run-bench/agreement.json
```

`run-bench/producer.json` 标明测量方，`run-bench/receipts` 按请求哈希存放回执（见[交换一个位置的测量](#交换一个位置的测量)）。
支持传感器成像的 Engine 可以直接生成回执（见[用已安装的 Engine 测量](#用已安装的-engine-测量)）。
`evaluate` 和 `focus` 可用 `--samples 64 128`（配置中须有两项收敛误差限）或 `--settings FILE` 对同一镜头改用其他采样。配置中的 `sampling_qualification` 不适用于改用的采样。`denser.json` 就是这样的第二次读数。

只有用到某项操作时，才在配置中加入对应的字段。

| 加入 | 用途 |
| --- | --- |
| `base_min_mtf`、`min_illumination`、`max_distortion`、`f_number`、`efl_relative_tolerance`、`base_max_ttl_mm`、`min_rear_mm`、`min_glass_mm`、`min_air_mm` 中的任意几项 | 判断该限值。未给出的限值不产生判定，列在 `limits_not_declared` 中。一项都没有时，结果为 `NOT_ASSESSED`。照度、畸变和焦距限值可设为 `null`，表示尚未确定。`min_glass_mm` 可写成 `{"default": 0.35, "材料": 0.2}`。它是制造限值，只按标称镜头判断。装配件仍保留厚度读数，并继续检查实体和空气间隔。只给出这一项时没有限值可判断装配件，其结果为 `NOT_ASSESSED`，也没有通过数。 |
| `target_min_mtf`、`target_max_ttl_mm` | 在 `qualify` 中为标称镜头设定更严的目标，不参与任何单个位置的判定。各采样级别在结果旁另列 `target_mtf`。 |
| 两个以上 `pupil_samples`，加上 `mtf_tolerance` 和 `illumination_tolerance` | 比较采样密度。`refinement` 取 `adaptive`（首对一致即停）或 `all`（测完全部密度，以最后一对为准）。 |
| `sigma` | 生成制造装配。半径用 `radius_fraction` 或 `radius_mm`，厚度用 `thickness_fraction` 或 `thickness_mm`，可任意搭配。不适用的误差可以省略。`truncate_sigma` 设定正态抽样的截断位置，默认为 3。 |
| `stop_position`：`independent` 或 `proportional` | 光阑两侧各有独立的空气间隔误差，或在间隔中保持原来的比例。与顶点共面的光阑随该顶点移动。 |
| `first_order`：`as_built` 或 `centered` | 焦距和 F 数取自实际装配，或取自去除偏心和倾斜后的同一轴向系统。畸变使用同一焦距。 |
| `losses`：`{"interfaces": false, "bulk": false}` | 不计界面损耗或玻璃体损耗。截光始终计入。 |
| `materials`、`temperature_c`、`--catalog-version` | 限定材料、核对温度，或将玻璃数据与某个目录版本比较。序列文件必须给出目录版本。 |
| `half_stroke_um` | 限制像面行程，并可使用 `--n`。`--shifts-mm` 接受任意互不相同的带符号位移，可以不含零位。 |
| `samples`、`min_passes`、`grid` | 运行完整研究，分别给出批次大小、通过数门槛和嵌套调焦网格。 |

单一密度的状态为 `MEASURED`，并标明 `convergence: NOT_CHECKED`，限值按该密度的读数判断。如果此前的证据已验证这一设置，
可在 `sampling_qualification` 中写明 `{"basis": "...", "evidence_sha256": "..."}`。Kit 原样记录，不核对其内容，收敛状态仍为
`NOT_CHECKED`。只有两个密度一致时才给出 `CONVERGED`。测量方未能解决的读数仍为 `UNKNOWN`，已证实的遮挡或无效实体仍判失败。

`agreement` 比较同一镜头、同一次抽样的两个位置或两份调焦结果。视场相同时逐点比较，视场集合不同时比较最差的 MTF、照度和畸变。
两份调焦结果可以使用任意两组位移。它列出差值、超出的误差限和改变的判定。没有共同证据时为 `UNKNOWN`。

两个示例文件给出了完整的研究设置。[v0.4](../farema/optics-v0.4.json) 用 17 个视场、单一密度 64 和九个调焦位置，尚待定标。两份文件都不限制镜片数、非球面数、外径和玻璃类别，有此类规则的使用方需另行检查。
[v0.3](../farema/optics-v0.3.json) 用 33 个视场，最多加密到 513 采样。它们只是某个使用者的数据。本页其余部分以 v0.3 为例。

## 运行一个小型消费端示例

从源码工作区运行，事先安装公共目录快照 `2026-10-28.1`，使用新输出目录。
原始[顺序处方](../farema/optics/probe.seq)和对应的[Zemax 文本](../farema/optics/probe.zmx)
分别用 cm 和 mm 表示同一系统。[原生副本](../farema/optics/probe.json)内嵌该快照的材料数据。
导入后的处方包含独立光阑、胶合双片和一片单透镜。探测器固定在 Z = 26.5 mm。
从第一折射面顶点算起的总长为 25.5 mm，后部轴向间隙为 18 mm。导入成功并不代表光学性能合格。

```sh
os-optics-kit study imaging import docs/farema/optics/probe.seq \
  --profiles docs/farema/optics-v0.3.json --task wide-angle --catalog-version 2026-10-28.1 \
  --out run-optical/design.json
os-optics-kit study imaging batch run-optical/design.json --namespace development \
  --name example --seed 7 --out run-optical/table.json
os-optics-kit study imaging assemble run-optical/design.json --batch run-optical/table.json \
  --unit 0 --out run-optical/unit.json
```

为三个位置各生成两个采样密度的**模拟**回执。这个样例只验证算术和调度，不预测示例镜头的性能。

```python
from pathlib import Path
from os_optics_kit import workflow_common as wc
from os_optics_kit.study.imaging.focus import offsets
from os_optics_kit.study.imaging.measurement import request
from scripts.common_plane_fixture import SYNTHETIC, measured

out = Path("run-optical")
unit = wc.read_json(out / "unit.json")
wc.write_json(out / "producer.json", SYNTHETIC)
for shift in offsets(unit["profile"]["half_stroke_um"], 1):
    for density in (129, 257):
        sample = request(unit, shift, density, SYNTHETIC)
        reading = measured(sample)
        wc.write_json(out / "receipts" / (sample["request_hash"] + ".json"), reading)
        if shift == 0 and density == 129:
            wc.write_json(out / "example.json", reading)
```

```sh
os-optics-kit study imaging request run-optical/unit.json --samples 129 \
  --producer run-optical/producer.json --out run-optical/request.json
os-optics-kit study imaging consume run-optical/request.json run-optical/example.json \
  --out run-optical/check.json
os-optics-kit study imaging focus run-optical/unit.json --n 1 --producer run-optical/producer.json \
  --receipts run-optical/receipts --out run-optical/focus.json || test "$?" -eq 2
```

`check.json` 的最小 MTF 是 1/3。最后一步预期退出码为 2，`focus.json` 中为 `UNKNOWN`。
三个位置都在 257 采样时收敛，但[暂定配置](../farema/optics-v0.3.json)中的相对焦距公差、
最小相对照度和最大畸变尚未确定。应在新版本配置中提供经确认的限值，再判断这些约束。
误差尺度和[消费端读数](../farema/optics/j1-v1.json)为模拟数据。三个任务的参数范围、公差表、
装配样本数、半行程、通过数门槛和网格策略都来自数据文件。尚未完成研究认证。

## 输入与配对

- 从提供的文件选择 `wide-angle`、`fast-compact` 或 `compact-telephoto`，也可以给出其他带版本的配置。
  `task_profile` 合并公共字段与任务覆盖项。任务专用表会整体替换对应的公共表。
  文件用 `import_prescription` 导入，原生 Project 用 `prepare` 处理。导入时按指定目录核对材料，
  包括色散、波段和体损耗。编辑后需重新导入。目录变化会改变测量身份。
  确保声明的 `temperature_c` 与任务相符。自包含的匿名 Project 在合格判定中保留交付时的
  `key`，应与导出的文件夹名称核对。
  一次比较中所有样本都必须使用同一目录快照。
- 适配器采用无穷远物体、20 °C 空气、平面法向为 +Z 的探测器、一个物理光阑以及独立的圆形光学体，
  每个胶合组使用一个模型。支持平面、球面、圆锥面和最高 A16 的偶次非球面。
  在空气间隔处分组，使用一个配置。标称镜头只在自身的像面位置参加合格判定。不支持附着在组件上的探测器或小于 90° 的
  接收半角。如果探测器有边界，每条主光线都须落在有效区域内，计入偏移并排除中央遮挡。
  从居中系统开始施加制造误差。
  Engine 检查实体有效性和重叠。Kit 用连续截面界检查玻璃厚度、空气间隔和后部间隙。
  仅有宽松下界不能证明违规。曲面壁厚恰好等于限值时可能仍为未知，请留出少量余量。无法确定的接触仍为未知。
- `assemblies.batch` 建立可以按地址取样的表。示例配置用 32 个开发样本和 128 个验证样本。
  搜索批次需明确给出 `--count`。每个标量独立取自限定在输入标准差 ±3 倍以内的标准正态分布。
  地址包括任务、命名空间、批次名、种子、从零开始的样本编号、误差类型、从物侧起的组序号、
  组内成员和轴。`--ordinals` 接受 JSON 映射，将实例 ID 映射到递增的正整数槽位，
  可为缺少的组留空位。标称处方及其所有装配件使用同一映射。
- 不给出批次和样本号时，`assemble` 生成标称装配。正的半径误差使正负半径的绝对值都变大。相对误差和绝对误差共用同一个标准抽样值。
  共享胶合界面只改一次。玻璃厚度和空气间隙的误差向像侧传递。每组沿 X 和 Y 偏心，
  绕第一顶点先按设计 X 轴再按 Y 轴倾斜，单位为弧度。传感器的绝对 Z 位置独立抽样，
  最后一段间隙由该位置推导。
- 在单独的评估工作区处理封存数据。给 `commit-sealed` 提供设计、`--name`，并用多次
  `--exclude-seed` 列出已有批次的种子。另存摘要。调用 `assemble` 时提供私有 `--commitment`、
  留存的 `--digest` 和样本编号。种子、装配、观测与判定都不能进入搜索。一次性承诺检查完整性。
  隔离和披露时机由宿主负责。Kit 拒绝绑定到交付组合的宿主会话创建或打开封存批次。
  封存表不能用于调整网格。

## 交换一个位置的测量

`measurement.request` 接受装配、以 mm 为单位的位移、出瞳采样密度和
`producer(kind, name, revision, wheel_sha256=...)`。`engine` 必须指定源码修订和 wheel SHA-256，
模拟样例用 `synthetic`。[研究请求](evaluation-adapter.md)包含移动后的 Project、
计入哈希的 `labels.imaging` 规格和 `labels.focus_lock`。哈希涵盖任务配置、目录、装配、
调焦指令、测量方和请求视场。评估器以 `<request_hash>.json` 返回结果。
`measurement.consume` 检查一个采样级别。解读通过结果前请查看命令输出中的 `producer.kind`，
合成结果仅说明示例数据的情况。`measurement.evaluate` 按密度依次调用指定的读取函数。
回执包含 `api`、`model`、`producer`、`units`、`request_hash`、`status`、`pupil_samples` 和 `seconds`。

| `MEASURED` 所需证据 | 约定 |
| --- | --- |
| `sensor`、`chief_nm`、`f_eff_mm`、`f_number` | 保留物理原点、成像符号和基向量。实测有效焦距与规定的 `f0_mm` 分列。 |
| 有序 `fields` | 视场角 `atan(r h / f0)` 用弧度，方位角用度，入射方向用设计坐标。轴上只计一次。示例配置每个完整密度均取 33 个方向。 |
| `chief_uv_mm`、`point_xyz_mm`、`basis_uv`、`direction` | 像点等于探测器原点加上 u、v 基向量分别乘以主光线坐标。轴上用 x/y，轴外依次用径向和垂直方向。 |
| `lines`、`mtf` | 波长用真空 nm。每条谱线给出单位入射功率的透射 `dc`、`projected_sr`、两个归一化的复数 `otf` 对和统一的 `origin_uv_mm`。回执可另给 `incident_area_mm2`，此时每条谱线还要给出 `transmitted_mm2`，两者之比必须等于 `dc`。保留相位和横向色差。不计像素响应。频率用 cycles/mm。 |
| `relative_illumination`、`distortion`、`lost_rays` | 说明被裁剪或损失的光线。先按入射功率加权求和投影辐照度，再除以同一装配的轴上值。在主波长上减去轴上点和带符号的理想矢量，误差模长除以 `f_eff tan(theta)`。轴上畸变约定为零。 |

Kit 在两个方向上都按 `abs(sum(w D H) / sum(w D))` 核对所报模值。
当 `w=(.25,.5,.25)`、`D=(1,.5,1)`、`H=(.6,-.2,.6)` 时，预期为 1/3。等直流权重时为 .2。
暗谱线的传递函数可为空。入射权重为 0 的波长可以不列入 `lines`，已安装的 Engine 也不测量它。总通量为零时没有可归一化的测量值。
频率接近零时，对光瞳采样求和可能使某个颜色的模略大于 1。不超过 1.0001 时予以接受，此时 `mtf` 记为 1。
对于空气中的无源系统，`dc` 在 0 到 1 之间，`projected_sr` 在 0 到 π sr 之间。

分别保留 `UNSUPPORTED`、`UNKNOWN` 和 `EXECUTION_ERROR` 并附上原因。
`OBSTRUCTED` 需要独立的物理否决证据，包含表面、视场和依据。缺失回执是输入错误。
明确的未知结果属于证据。完整比较尝试 129、257，必要时再取 513。
相邻级别的每个 MTF 变化不得超过 .005，每个相对照度变化不得超过 .01，且不可跨越判定门槛。
到最后一对仍未解决时判为未知。`--quick 0 .5 .8 1` 以任一密度只读取这些视场半径，不能用于验收。

## 用已安装的 Engine 测量

```sh
os-optics-kit study imaging producer --revision "$ENGINE_SHA" --out run-bench/producer.json
os-optics-kit study imaging measure run-bench/request.json --out run-bench/receipt.json
os-optics-kit study imaging evaluate run-bench/lens.json --producer run-bench/producer.json \
  --receipts run-bench/receipts --measure --out run-bench/reading.json
```

`producer` 记录已安装 Engine 的身份：构建号、你给出的 Git 提交号和 wheel 的 SHA-256，并逐一比对已安装文件与 wheel。
Engine 不是从本地 wheel 安装时，用 `--wheel FILE` 指定文件。`measure` 回答一个请求。`evaluate` 和 `focus` 加上
`--measure` 时只测量缺少的回执，已有回执保持不变，因此中断的搜索可以继续。在 Python 中使用
`acquire.installed_producer` 和 `acquire.measure`。

`focus` 把同一采样密度下缺少的位置合并成一个 Engine 请求，每个请求最多 8 个位置。不必为每个位置重新追迹镜头。
对公开的示例镜头，三个位置约省时 30%，八个位置约省时 25% 到 40%。每个位置仍有自己的回执，以自己的请求哈希命名，`seconds` 为平均分摊的时间。
其数值与单独测量该位置的结果相差约 1e−10。在 Python 中把 `acquire.measure_positions` 和 `together=True` 传给 `focus`。

Kit 每个请求只发送一个采样密度，不附收敛误差限，密度之间的比较由 Kit 完成。Engine 负责光线、光瞳以及玻璃和表面损耗。
Kit 对结果改名，检查坐标系、视场、波长和损耗设置，并用各颜色的数据重新计算多色 MTF。
全暗的颜色、完全被挡的视场和未解决的光线各有不同的结果。`first_order: centered` 时，另一个请求读取
居中镜组的焦距和光圈数。

测量适用于带物理光阑的折射镜头，表面可为平面、球面、圆锥面或偶次非球面，倾斜和偏心也在范围内
（见 [Engine 传感器成像](https://github.com/JunLin615/os-optics/blob/main/docs/engine/SENSOR_IMAGING.md)）。超出范围或 Engine 没有该报告时结果为 `UNSUPPORTED`。玻璃损耗需要 Project 目录中的透过率数据。
缺少数据时状态为 `UNSUPPORTED`，结论为 `UNKNOWN`，除非配置把 `bulk` 设为 `false`。耗时随采样密度的平方增长。33 个视场的镜头在 129 时约需半分钟，
在 513 时需要数分钟。

光阑位于透镜表面时，以 Project 的 `system_aperture.stop_surface_id` 所指表面为准。中继镜头的像与景物同向时，把 `image_sign`
设为 -1，回执给出焦距的绝对值。实际成像方向与设定相反时结果为 `UNSUPPORTED`，这类中继镜头使用
`first_order: centered` 时也一样。轴上光束先被其他边缘限制而不是光阑时，没有光圈数。
配置未设 `f_number` 限值时，其余读数仍可使用。

## 调焦、收集和比较

1. 对标称装配运行 `focus`，省略位移参数，即在原像面测量。各装配样本使用 `--n N`，按 `j a / n` 提供回执。
   `j` 从 `−n` 到 `n`，包含零。也可用 `--shifts-mm` 给出自选位移。半行程 `a` 从 µm 到 mm 只转换一次。正向移动增加总长。
   每个位置重新检查几何和全部约束。所有视场、颜色和方向共享同一个平面。
2. 检查 `uncompensated`、`selected`、`outcome`、`optimum`、`best_mtf_bounds` 和 `positions`。
   在满足其他基本约束的位置中，选择最小 MTF 最大的设置。相同时先取绝对位移较小者，
   再取带符号位移较小者。一个已证实通过的位置可确定该件通过，即使最优位置仍然未知。
   独立的机械否决可以省去追迹。总长和后间隙的排除计数使用两种轴向长度同时已知的位置数为共同分母，
   包括光学计算提前退出的位置。仅严格越界时计数，两项独立，可同时发生。等于限值时通过。
   覆盖率和缺失数随比例一起报告，不改变良率。
3. 每个设计执行一次 `collect DESIGN NOMINAL UNIT... --out DIR/lens.json`。从原始回执逐件重建抽样、
   请求和约束判定。保留原始文件。紧凑表保存各位置的摘要。`qualify DESIGN DIR/lens.json` 检查
   同一标称设计和一个完整批次。要给出良率结论，应使用未参与任何设计选择的抽样。通过数区间为 [已通过，已通过 + 未知]。
   门槛为 52 时，52 次、51 次以及 51 次加 1 个未知分别给出通过、失败和未知。
4. 将三个开发设计在 `n=64` 的表放进同一目录。`compare DESIGN DEV_DIR` 从 DESIGN 读取任务，
   在相同样本上比较嵌套的 `n=4,8,16,32` 和 64。这一步要统计通过数，因此任务必须设有像面位置的限值。
   没有限值时，用 `agreement` 比较两份对焦结果。每个设计最多允许一个通过判定不一致，
   至少 95% 的可比最优 MTF 差值不超过 .005。检查不可行样本的原因。`VALIDATE` 给出最小合格网格。
   每个新验证批次使用 128 个样本，以建议 n 的两倍（即列表中的下一档）测量，追加一次 `--validation DIR`。
   较粗网格的读数取自较密网格，因此每一档须是前一档的整数倍。
   通过数资格和联合交付判定均不得改变。升级时需要新的批次名和种子。
   `REVIEW` 表示证据尚未解决或没有合格网格。`COMPARED` 只描述所提供的证据及其测量方。

所有命令均要求 `--out` 指向新文件。退出码 0 表示操作完成或通过，1 表示确认失败，
2 表示未知或判定不完整，3 表示模型不支持，4 表示错误。完成导入或核对一份回执都不能判定验收。
有关测量方、资源和独立评估边界，见[小规模交换示例](../../scripts/imaging_probe.py)、
[计时程序](../../scripts/imaging_benchmark.py)和[交付指南](delivery.md)。

## 将原生探针交给独立测量方

使用源码工作区和从本地开发 wheel 安装的 Engine。将 `ENGINE_SHA` 设为构建该 wheel 时
使用的完整 Git 提交号。脚本将已安装的 Engine 文件逐一与 wheel 比对并记录其 SHA-256。
此探针需要扩展公共目录 `2026-12-03.1` 中的材料损耗数据。在 Kit 根目录运行。

```sh
python -B scripts/imaging_probe.py --engine-revision "$ENGINE_SHA" --catalog-version 2026-12-03.1 \
  --out run-exchange --requests-only
python -B scripts/imaging_benchmark.py --engine-revision "$ENGINE_SHA" --catalog-version 2026-12-03.1 \
  --task fast-compact --phase search --steps 4 --out run-timing --smoke
```

[交换输入](../farema/optics/j1-v1.json)采用非研究用镜头，空间频率为 50 周期/mm。
扰动后的原镜组及其旋转 90° 的副本使用同一次抽样。这支短镜头会截断广角任务边缘视场，
因此探针采用镜头自身的焦距尺度 22.274863314354427 mm 和 2 mm 半像高。
`requests/` 包含九个原生请求：两种姿态和 `unresolved.json` 各三个密度。后者是同一镜组，误差限为 1e−12，
此处任何密度都无法满足。独立的 `obstruction/request.json`
将光阑沿 X 移动 4 mm。

与测量方比对时，换一个新输出目录，将第一条命令中的 `--requests-only` 换成
`--receipts DIR`。在 DIR 下提供以下文件。

- 每种姿态提供达到收敛所需密度的 `<request_hash>.json`。在随传感器旋转的坐标系内，
  匹配视场的主光线交点偏差不得超过 1e−8 mm，MTF 和相对照度需满足配置中的误差限，
  有效焦距、光圈数和相对畸变的误差限分别为 1e−8 mm、1e−8 和 1e−7。
  各光学约束判定均不得翻转。相反视场的差异必须超过示例的舍入噪声下限。
  结合采样误差检查这些差异。
- `spectral.json` 的 `input` 等于 `spectral-input.json`，`unequal_mtf` = 1/3，
  `equal_mtf` = .2，误差限为 1e−12。把 `unresolved.json` 各请求的回执放在 `unresolved/`。
  末级 257–513 比较必须显示违反收敛条件。另附 `obstruction/request.json` 和带独立物理否决
  证据的匹配 `obstruction/receipt.json`。请求或构建不符将被拒绝。

省略这两个选项时，程序用已安装的 Engine 测量上述各项，并按同样方式检查。`--jobs N` 设定进程数。
此时 `report.json` 的 `status` 为 `COMPARED`，约需 20 分钟 CPU 时间。

`--legacy` 改为运行小规模原生诊断及单独的合成演练，不作任何判定。没有传感器成像的 Engine 也运行这些诊断，
并以退出码 3 结束。检查 `report.json`、`radiometry.json` 和两组原有 MTF 分析。
已追迹的光束受到遮挡时，样本外的功率仍可能未知。仅凭这种遮挡不能独立否决。

[计时输入](../farema/optics/benchmark-v0.3.json)按各机械包络缩放原创探针。
这些镜头不能证明任务可行。`--smoke` 运行一次预热和三个短周期，每次读取四个保存的案例
（含一个重叠案例），每条序列取两个快速候选，另检查两个标称设计和每个设计的同一件配对样本。
没有测量方时只对几何和一阶诊断计时。在 `timing.json` 中检查 `optical_evidence`、
实际调用次数及位置覆盖率。通过 Python 调用 `replay_cycles` 前，先在 `manifest` 的返回值中
加入正整数 `n` 和带版本的 `producer`。快速读取返回 `consume` 的原始层级，每个完整位置返回
`evaluate` 的原始层级。配对设计共用样本 ID，同一周期中的测量请求必须各不相同。
只有引擎完整覆盖时才会报告 `MEASURED`。有测量的合成或缩减运行
报告 `PARTIAL`。不带 `--smoke` 而使用 `--manifest-only` 可以仅查看搜索、验证
或额外细化的计划输入。计时获准后，`--evaluator module:function` 在进程内接收单个请求并返回
一份回执。将所选网格的验证与网格加倍后新增位置的计时分开。程序报告本地 CPU 和实际耗时
的最大值、进程峰值内存、可用的 I/O 数据和已保存操作记录的字节数。
程序不能计量子进程或证明部署容量。
