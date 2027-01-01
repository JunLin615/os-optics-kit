# 自选有限光源和接收面的测量

[os-optics-kit](../../README.zh-CN.md) · [English](../en/observations.md) · 简体中文

先选需要回答的问题。每种测量可以单独用，同一请求里的测量共享已算出的交点。没有工程时，可以用有明确假设的
输入试算。缺少眼位时，可以只给方向分布。实际器件的亮度、对比度和杂散光仍受观察条件、光谱、镀膜及散射影响。

| 要回答的问题 | 入口 | 应读出的证据 |
| --- | --- | --- |
| 屏、元件和理论像在哪里？ | [placement、estimate、build](observation-arrays.md) | 有向法线、四角、镜像、局部方向、净孔和分块 |
| 拿到多少光？ | `power`、`flux`、`ledger` | 登记面功率、筛选后的采样功率、全局收支，各有自己的分母 |
| 光从哪里来？ | [records、paths、via](observation-paths.md) | 光源、发射样本、谱线、分支、穿越次序、互斥路径功率和未知项 |
| 局部像偏向哪里？ | [spot、focus](finite-imaging.md) | 各物点相对目标的偏移、展宽、分位半径和分轴最佳截面 |
| 从这个位置能看到什么？ | [views、repeats](observation-views.md) | 方向、瞳孔或相机，覆盖、漏光、有效样本和选定窗口的亮度 |
| 图案还能分辨吗？ | [chart、png](observation-charts.md) | 线对、点阵、白黑场、图层功率、像素间距及对比度的适用范围 |
| 如何比较或继续试算？ | [search](observation-search.md)、[study](studies.md) | 基线、条件、约束、最差点、未决项、代价和可复算参数 |

## 从任一入口开始

`os-optics-kit observe catalog` 列出每个操作的输入、代价、精度提示与限制。
以下命令可按需选用。文件名以当前目录为准，请求中引用的文件相对于请求文件。已有输出受保护，可显式加
`--overwrite` 替换。不要将输入或已保存的运行目录用作输出。

```sh
os-optics-kit observe example channels --out request.json
os-optics-kit observe estimate request.json
os-optics-kit observe run request.json --checks placement
os-optics-kit observe plan request.json
os-optics-kit observe build request.json --out project.json --map faces.json
os-optics-kit observe run request.json --save evidence.json --out report.json
os-optics-kit observe run evidence.json --read-only --plane IMG --checks flux paths
```

- `example` 还可选 `placement`、`layers`、`views`、`photometry`、`chart` 或 `search`。示例尺寸、反射率和阈值可以独立修改。
- `checks: []` 不触发建模或追迹。单独 `placement` 不展开阵列。给出板上一点 q、单位法向 n 和物点 p，
  几何镜像为 p′ = p − 2n[n·(p−q)]。有厚度和间隙时，实测交点可以偏离这个位置。
- 选择 `array` 或 `project` 之一。后者接收原生工程对象或文件名。也可直接在 `run` 命令后给原生工程并用
  `--checks` 指定操作。多面时优先使用每项的 `plane`，其次为请求中的 `plane`、唯一目标面、明确的像面或唯一登记面。
  没存下来的目标面会标为不可用。查看工作台时用同一面 ID，地址栏可指定 `?observation_id=IMG`。
- `build` 生成的工程独立可编辑。`--map` 另存逻辑成员、物理面 ID、镜组和坐标。对手写原生工程，
  可通过请求的 `groups` 和 `frames` 明示等价信息。需要正式的完整运行和三维查看时，可另行执行
  `os-optics project run project.json --out-dir RUN`。观察证据文件只含选定内容。

## 查看实际穿过接收面的光

原生三维预览可能只含发射序列开头的光线。即使预览全部错过接收面，保存的交点表中也可能有计入记录。
在 Live 里按 ID 选面可看部分实际落点。也可以直接从已有文件导出离线交互页。

```sh
os-optics-kit observe scene RUN --plane IMG --out hits.html
os-optics-kit observe scene evidence.json --plane IMG --limit 24 --out paths.html
os-optics-kit observe scene evidence.json --layout RUN --plane IMG --out assembly.html
```

三条命令互相独立，均不追迹。只有完整运行目录 RUN 时，页面使用该次运行的几何和已记录交点。
只有证据文件时，页面使用其中可用的矩形或圆形参考面和交点。缺少中间坐标时只标落点。
两者一起使用会检查工程、引擎输入、构建和追迹标识，以及场景文件的完整性，路径仍只取自证据文件。
可从接收面的法向两侧观察，按类别和样本切换，选中一条带事件的路径后可放大交互位置。

若本来就要追迹，可在 `observe run request.json --save evidence.json` 上加
`--representatives 8`，限量保留几条带坐标的计入样本。数量是上限，各类不保证都有。
若需查看许多样本的交互细节，可选 `--record events`，数据量会明显增加。
这些选项本身不触发追迹，也无法补回旧文件没有保存的事件。去掉选项即可沿用原有记录方式。

将 `{"artifact":"evidence.json","plane":"IMG","select":{"classes":["one_each"]},"limit":12}`
另存为请求文件交给 `scene`，可仅显示两组各反射一次的样本。也可使用测量时的 `view` 窗口。
默认最多展示 32 次计入穿面，可设 1 至 512。页面在类别间轮流选取，优先保留完整路径和不同发射。
同一几何可能只展示一次。匹配次数在抽样前统计，若只保存了代表样本，匹配范围仅限这些样本。
线色、点径和显示数量没有光度含义，统计功率、杂光和亮度应使用相应测量。

## 同一次追迹，几种统计口径

```python
from os_optics_kit.observation import ObservationCache, evaluate, example, plan

q = example("layers")
q["array"]["monitors"] = [{"id": "entry", "center_mm": [0, 0, -2], "size_mm": [8, 8]}]
q["checks"] = [
    "power",
    {"kind": "flux", "id": "inside", "via": {"plane": "entry"}},
    {"kind": "paths", "options": {"representatives": 1}},
    {"kind": "spot", "select": {"classes": ["one_each"]}},
]
cache = ObservationCache()
print(plan(q, cache_dir=cache)["outputs"])
r = evaluate(q, cache_dir=cache)
print(r["cost"], r["checks"]["inside"]["coverage"])
q["mode"] = "read_only"
q["checks"] = [{"kind": "flux", "select": {"region_mm": [-1, -1, 1, 1]}}]
print(evaluate(q, cache_dir=cache)["cost"]["traces"])
```

每一项可加不同的 `id`。采样操作默认读取计入功率的全部穿越。`counted: false` 保留所有穿越，
`select: {"counted": false}` 仅取未计入的穿越。`crossing` 可取 `first`、`last` 或 `all`，在同面计数与空间筛选前解析。
`via` 要求同一次追迹中更早经过某个面，可独立指定 `plane`、`crossing`、`counted`、`select` 和 `view`。
多个下游分支可以共享一个上游交点。只汇总目的面的权重。未匹配某个入口窗口和缺失前驱记录要分开读，二者都不足以证明绕板。

`one_each` 说明两个指定镜组各反射一次。还需根据目标位置和观察条件决定哪些光属于主像。
`power` 包括光束和采样源。需要核查未追光线可能达到的功率时，给它加 `"options":{"bounds":true}`。
`flux` 只对选中采样源交点求和。透明面可以重复穿越，多个透明面的读数不能相加作为系统输入或输出。

在功率只有下界时，`power` 保留 `value_basis` 内的依据和遗漏项，达标判断可返回未定。
`evidence.recorded_limits` 汇总已有的面功率限制。若能读到因超出模型范围而终止的功率，
`global_terminated_out_of_model_W` 给出全系统该项，不能直接加到某个观察窗。
未记录的量仍未知。只读旧运行时缺少事件历史，也能独立读取已有交点和功率。

## 从亮度到观察窗口

`observe source lamp.json` 接受下面的输入。两行光谱只演示单位换算。各项权重是波段积分后的相对辐射功率，
光效单位是 lm/W。实际使用时请给出实测值或明确说明假设。

```json
{
  "size_mm": [4, 3], "luminance_cd_m2": 800, "calibration": "illustrative",
  "spectrum": [
    {"wavelength_nm": 510, "relative_power": 2, "efficacy_lm_W": 350},
    {"wavelength_nm": 600, "relative_power": 1, "efficacy_lm_W": 430}
  ]
}
```

均匀单面朗伯矩形的发光通量为 πLA，面积 A 用 m²。先删去旧的 `power_w`、`wavelength_nm` 和
`spectral_lines`，将输出的 `source` 合入 `array.source`，保留位姿、种子和采样数。把输出的
`photometry` 放进 `views` 检查的 `options.photometry`。`observe example photometry` 展示完整的单色接线方式。
接收光通量除以指定窗口的 ∫∫|n·d| dΩ dA 才是窗口平均亮度。报告面积、方向、投影立体角、有效样本数，
分别给出总光和选定类的结果。只给颜色名称无法唯一确定光谱。窄窗下样本不足时，允许另选重复试验或只报范围。

## 只读、限额与结论

- `artifact` 读取带校验摘要的观察证据，`run` 读取经过完整性校验的原生运行。任一输入都只读快照。
  可附上工程检查物理输入是否相同。`plan` 中的 `saved_scope` 和 `evidence_gaps` 显示已知缺口。没有历史的旧结果仍能计算
  已保存的功率和方向分布，无法仅凭预览线推断孔内反射。
- `record` 默认 `auto`，还可选 `none`、`summary`、`crossings`、`events`。
  `{"detail":"summary","representatives":3}` 只取汇总和少量示例。记录截断保留原始交点的计数与功率。
- `--cache-dir DIR` 复用自包含工程的匹配证据，默认不落盘。修改阈值、分析窗口或已记录面的选择可以复用。
  更换光源、几何、采样、引擎、镜组或要求更丰富的记录可能需要新追迹。外部图案和目录依赖不自动复用。
  `--read-only` 或 `"mode":"read_only"` 在未命中时也不追迹。
- `budget` 可指定 `max_traces`、`max_samples`、`max_crossings`、`max_storage_bytes`、`time_limit_s`、
  `max_memory_mib`。追迹次数计入额外的荧光或拉曼激发追迹。采样数按声明的发射位置计算，共用位置的谱线另列。
  交点上限约束历史明细，存储上限约束本次写出的证据与磁盘缓存，报告另计。时间和进程内存按检查点控制，
  散射、分支和探针会增加开销。`reference_cost` 可提供可比试算的 `cost` 以估计量级。搜索另有 `--workers` 和 `--resume`。
- 命令退出码 0 表示执行完成，2 表示请求的测量或保存有未完成项，4 表示命令或输入错误。分别看 `status`、
  `applicability`、`coverage`、`identity.currentness` 和 `decision`。可给单项添加
  `"test":{"path":"power_W","min":0.00001}`。未设阈值保留数值。截断、过期或不适用时不声称通过。
  登记功率达到目标也无法单独证明图像清晰。

## 复用数据时如何判断

- 一次记录可以只查发射数、交点数或功率。若窗内没有样本，记录功率仍为零。
  检验 `samples` 可以确认这一事实。对采样通量和路径类的功率、份额，若没有来自至少两次不同发射的
  有效贡献，阈值判断保留为未决。采样数量达到这个下限仍不代表收敛。
- `coverage.model_limits` 列出影响所选光的原生模型适用范围问题。例如镀膜超出可用角度时可以查看计算值，
  受影响的测量不能判定达标。不受该问题影响的接收面或谱线仍可单独检查。
- 比较相同工程的读档时，还要检查引擎构建版本。若版本不匹配，保留数值并标为 `unverified`。
  自动分组允许改变阵列尺寸，显式重分镜组会改变比较条件。一个测量里的选择和统计必须使用一致的镜组、
  方向和参考板定义。跨面配对若发现工程或追迹身份冲突，会将对应交点列为无法确认。
