# os-optics-kit

**OS Optics 的工具、可由引擎复现的案例和一个 Agent 技能。**

[English](README.md) · 简体中文

[![PyPI](https://img.shields.io/pypi/v/os-optics-kit.svg)](https://pypi.org/project/os-optics-kit/)
[![Python](https://img.shields.io/pypi/pyversions/os-optics-kit.svg)](https://pypi.org/project/os-optics-kit/)

os-optics-kit 基于 [OS Optics](https://github.com/JunLin615/os-optics) 引擎，提供一个命令 `os-optics-kit`：
其中的工具可以按标识修改 Project、扫描参数、比较已保存的运行、绘图、生成报告、渲染演示级三维图、估计灵敏度和公差、
以可续跑的研究形式在并行工作进程中运行相互独立的评估、挑选目录元件、分析探测器测量数据、测量斜边 SFR 以及制作演示材料；一组案例，即可在引擎上重新运行并与记录结果比较的设计；以及一个与厂商无关的
Agent 技能 `optical-design`，任何编程 Agent 都可以加载：它的入口页面把 Agent 引导到每个工具的精简参考页和完整的工作流程。

| 名称 | 位置 | 内容 |
| --- | --- | --- |
| [`os-optics`](https://pypi.org/project/os-optics/) | PyPI | 引擎：光学元件目录、仿真、结果与三维视图 |
| [`os-optics-kit`](https://pypi.org/project/os-optics-kit/) | PyPI | 基于引擎的工具、案例和 Agent 技能 |
| [`os-optics`](https://github.com/JunLin615/os-optics) | GitHub | 引擎源代码、测试、文档与社区讨论 |
| [`os-optics-kit`](https://github.com/JunLin615/os-optics-kit) | GitHub | 本仓库：工具、案例、Agent 技能与贡献 |
| [`os-optics-lens`](https://github.com/JunLin615/os-optics-lens) | GitHub、PyPI | 已发表的镜头处方，作为镜头设计的初始结构（`python -m pip install os-optics-lens`）；见技能中的 `workflows/lens-starting-point.md` |
| [`os-optics-lc`](https://github.com/JunLin615/os-optics-lc) | GitHub, PyPI | 可选：LCOS 相位调制器的液晶盒物理（`python -m pip install os-optics-lc`），为 `os-optics-kit modulator` 计算响应表。一般的 SLM 任务不需要它，DMD 永远不用它。[选用哪个包](docs/zh-CN/modulator.md#选用哪个包) |
| [`os-mech`](https://github.com/JunLin615/os-mech) | GitHub | 可选工具，在独立进程中检查 CAD 实体。[在三维视图中定位挡光位置，扩大通光孔并复查](docs/zh-CN/mechanical.md)。 |
| [`os-render`](https://github.com/JunLin615/os-render) | GitHub | 可选工具，在独立进程中进行本地渲染。[对比实测挡光区间、检查非球面并用 Studio 渲染产品图](docs/zh-CN/render3d.md)。 |

**[Agent 指南（英文）](AGENT_GUIDE.md) · [本地查看器](docs/zh-CN/viewer.md) · [需求、方案与节点](docs/zh-CN/requirements-and-solutions.md) · [设计研究](docs/zh-CN/workflows.md) · [变焦研究](docs/zh-CN/zoom.md) · [CAD 导入与导出](docs/zh-CN/cad.md) · [镜筒](docs/zh-CN/barrel.md) · [DFX 筛查](docs/zh-CN/dfx.md) · [测量数据](docs/zh-CN/measurements.md) · [斜边 SFR](docs/zh-CN/sfr.md) · [独立评估](docs/zh-CN/independent-evaluation.md) · [演示材料](docs/zh-CN/presentation.md) · [外部工具](docs/zh-CN/interop.md) · [工作流程步骤（英文）](docs/workflow-recipes.md) · [参与贡献（英文）](CONTRIBUTING.md)**

## 安装

```bash
python -m pip install os-optics os-optics-kit
os-optics doctor
```

需要 Python 3.11 及以上版本。绘图需要 `plot` 扩展：`python -m pip install "os-optics-kit[plot]"`。系统视图和案例
插图由引擎生成，无需浏览器（`os-optics view RUN --no-browser --snapshot DIR --views iso`，透镜剖面用
`--section ALL`）；套件的演示级图片（`render`、`present`）需要 `render` 扩展和 Chrome 或 Chromium；MP4 动画
需要 `media` 扩展。在有对应 wheel 的平台上（Windows x64、macOS、Linux x86_64 或 aarch64 上的 CPython 3.11 到
3.14），套件会安装 STEP 和 IGES 的 CAD 读取器（`cadquery-ocp-novtk`，Open CASCADE）；STL 不需要它。
对于使用目录元件的案例，请将案例 `expected.json` 中的 `catalog` 值代入 `VERSION`，执行
`os-optics catalog sync --release VERSION`。虚拟环境和升级方法见引擎的
[安装指南](https://github.com/JunLin615/os-optics/blob/main/docs/zh-CN/installation.md)。

## 快速开始

```bash
os-optics-kit skills list
os-optics-kit skills show infrared             # 中波、长波红外镜头设计
os-optics-kit skills install --dest SKILLS_DIR
os-optics-kit cases list
os-optics-kit cases copy ideal-lens-focus --dest .
os-optics-kit cases verify ideal-lens-focus
cd ideal-lens-focus
os-optics project run project.json --out-dir run
os-optics-kit summary run
```

`skills list` 以紧凑 JSON 输出 Agent 技能及其参考页的索引；`skills install` 把技能安装到 Agent 宿主的技能目录
（`SKILLS_DIR`，见下文“Agent 技能”）。案例随软件包一起安装，因此 `cases copy` 和 `cases verify` 无需克隆仓库；`verify`
重新运行案例，并将运行状态和每个目标判定与记录结果比较。`os-optics-kit <命令> --help` 说明每个命令。

`os-optics-kit import-prescription objective.zmx` 使用随 Kit 安装的引擎，将顺序光学处方（`.zmx`、`.seq` 或 `.len`）转换为 `objective.project.json`。运行 `os-optics project check objective.project.json` 检查生成的 Project。[处方导入步骤（英文）](docs/workflow-recipes.md#import-a-sequential-prescription)说明如何指定玻璃目录并追迹导入的设计。

从需求出发，用 `os-optics-kit skills show design-from-scratch` 查看原生设计与视场测试示例。
运行 `os-optics-kit materials` 获取离线玻璃库路径，按 `os-optics-kit skills show materials` 的说明一次配置。
Lens 引导默认开启。用 `os-optics-kit mode lens off` 或 `os-optics-kit mode lens on` 保存偏好。
单次会话可设置 `OS_OPTICS_LENS_GUIDANCE=off` 或 `on`。关闭后，除非用户明确要求，助手不会主动推荐、
搜索或使用 Lens 数据。单次请求不会改变偏好，命令行仍可用。

其他起点：需要完整、已验证的 Project 时用案例（`os-optics-kit cases list`、`cases copy`）；需要已发表的镜头处方作初始结构时用
[os-optics-lens](https://github.com/JunLin615/os-optics-lens)（`os-optics-lens search`，再 `os-optics-lens project ID --out P.json`；
`os-optics-kit skills show lens-starting-point`）；手上有 .zmx、.seq 或 .len 文件时用 `import-prescription`。

`os-optics-kit cad import lens.step --material N-BK7 --out lens.json` 把厂商的 CAD 零件写成 Project：透镜按精确的
球面、平面、柱面或锥面写出，材料为你指定的玻璃；镜架写成不透明实体，光束在金属处被挡住；`--into bench.json`
把零件加入现有 Project。反方向，`os-optics-kit cad export design.json --lens L1 --out parts --spec spec.json` 把选中的
每个透镜元件写成 STEP 实体和标注公差的 ISO 10110 图纸（PDF 和 DXF），供加工厂使用；公差只来自规格文件，缺少公差的
零件是报价草图，并列出缺少的内容。[CAD 指南](docs/zh-CN/cad.md)说明角色、精度和限制。

## Agent 技能

套件作为一个 Agent 技能安装：`optical-design`。它的入口页面 `SKILL.md` 用中英文说明适用的任务——镜头设计、光学设计、
光路设计、光路仿真和空间光调制器（optical design、lens design、optical path design and simulation、spatial light
modulators：SLM、LCOS、DMD），并把 Agent 引导到每个命令的精简参考页和完整的工作流程；只有任务需要时才读取这些页面。

```bash
os-optics-kit skills install --dest SKILLS_DIR --dry-run  # 预览将写入、升级、删除或保留的文件
os-optics-kit skills install --dest SKILLS_DIR
os-optics-kit skills show                                 # 入口页面 SKILL.md
os-optics-kit skills show sweep                           # 一份参考页：tools/sweep.md
os-optics-kit skills show tolerance compensation.md       # 参考页的子页面
```

`skills install` 只写入一个文件夹 `SKILLS_DIR/optical-design/`，不在 `SKILLS_DIR` 顶层写入其他内容：`SKILL.md`
（唯一一个以此命名的文件）、`commands.md` 和 `contributed.md`（`contrib tool` 新增的命令）、`tools/` 下的命令
参考页、`workflows/` 下的工作流程、`contrib/` 下的贡献说明，以及记录已安装文件及其哈希的 `index.json`。领域指南
若有发布，将位于 `guides/`；目前尚无。`--only sweep,plot` 只在同一个入口下检查并写入指定的参考页，之前安装的其他
参考页保留且不被改动；`--dry-run` 只报告计划，不写入任何文件。若目标目录中已有的某个文件与套件发布过的所有版本都
不一致，安装会被整体拒绝（`DEST_FILE_DIFFERS`），除非使用 `--force`；若 `optical-design/` 内某个待写入文件的路径
上有符号链接，安装会被拒绝。

套件 0.5.0 及更早版本为每个工具安装一个文件夹，并写入 `SKILLS_DIR/skills.json`。只有当这样的文件夹中每个文件都是
套件发布且未被修改的文件时，`skills install` 才会删除它；旧的 `skills.json` 在它列出的文件夹都已不存在后删除；含有
被修改或外来文件的文件夹整体保留并在输出中报告（`legacy_kept`）。在 `optical-design/` 内，套件不再提供的文件未被
修改时删除，否则保留并报告。

## 本地实时查看器

`os-optics-kit view` 会在默认浏览器中打开一个绑定本机回环地址的只读页面，实时跟随原生 Project JSON 或已保存运行目录的变化，
并列呈现 3D 光路与追迹光线、完整功率账本、执行状态、观测面物理量、指标判定与新鲜度；无需安装 `[render]`/`[plot]` 扩展，
也无需云端账号。

```bash
os-optics-kit view run                     # 实时查看已保存的运行目录
os-optics-kit view project.json --run run  # 同时跟踪 Project 与运行结果的新鲜度
os-optics-kit view project.json            # 仅预览标称几何（明确标注未计算）
os-optics-kit view project.json --evaluate # 在临时目录执行一次显式本地计算
```

快照一致性、过期结果防护与中英文切换说明见[本地查看器指南](docs/zh-CN/viewer.md)。

## 演示材料

`os-optics-kit present` 把已保存的运行和研究整理成可直接用于幻灯片的材料：系统视图、结果图、比较图和动画，
并生成离线图库和可移植的材料包。所有内容都依据一份保存的 `presentation.json` 绘制，因此更换语言、背景、字号或
图片尺寸只需重新构建，无需重新仿真。

```bash
python -m pip install "os-optics-kit[plot,render,media]"
os-optics-kit present init run --out talk --title "Focusing lens"
os-optics-kit present build talk/presentation.json
os-optics-kit present build talk/presentation.json --out talk-zh \
    --set theme.language=zh-CN --set theme.background=light --set theme.font_scale=1.3
os-optics-kit present bundle talk-zh --out talk-zh.zip
```

尺寸、字体、方案比较、动画和交付方式见[演示材料指南](docs/zh-CN/presentation.md)。

## 案例

<!-- cases:start -->
### 镜头

| 案例 | 内容 | 领域 | 规模 | 目录 |
| --- | --- | --- | --- | --- |
| [achromatic-imaging](https://github.com/JunLin615/os-optics-kit/tree/main/cases/achromatic-imaging) | 声明式消色差物镜的三色成像 | 成像、色散、衍射 | 小 | 否 |
| [aspheric-lens](https://github.com/JunLin615/os-optics-kit/tree/main/cases/aspheric-lens) | 偶次非球面扩大 5 片镜头的视场：在 f/15.6 下比较 | 成像、衍射 | 中 | 否 |
| [cooled-mwir-imager](https://github.com/JunLin615/os-optics-kit/tree/main/cases/cooled-mwir-imager) | 以冷光阑为孔径光阑的制冷 3-5 µm 成像镜头 | 成像 | 中 | 否 |
| [cylindrical-light-sheet](https://github.com/JunLin615/os-optics-kit/tree/main/cases/cylindrical-light-sheet) | 柱面光片的厚度与传播范围 | 高斯光束、光束整形 | 小 | 否 |
| [dfx-review](https://github.com/JunLin615/os-optics-kit/tree/main/cases/dfx-review) | 光学目标满足，却很难制造的聚光镜 | 高斯光束 | 小 | 否 |
| [ideal-lens-focus](https://github.com/JunLin615/os-optics-kit/tree/main/cases/ideal-lens-focus) | 理想薄透镜的高斯聚焦 | 高斯光束 | 小 | 否 |
| [interop-metasurface](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-metasurface) | 作为虚拟元件的超表面透镜 | 纳米光子学、衍射 | 小 | 否 |
| [midwave-infrared-imager](https://github.com/JunLin615/os-optics-kit/tree/main/cases/midwave-infrared-imager) | 可制造厚度的五片中波红外成像镜头 | 成像、衍射 | 中 | 否 |
| [sonnar-telephoto-lens](https://github.com/JunLin615/os-optics-kit/tree/main/cases/sonnar-telephoto-lens) | 六片 Sonnar，f/2.4，在完整入瞳上测量 | 成像、衍射 | 中 | 否 |
| [three-group-zoom](https://github.com/JunLin615/os-optics-kit/tree/main/cases/three-group-zoom) | 像面固定的三组元变焦 | 成像 | 小 | 否 |

### 自由空间平台

| 案例 | 内容 | 领域 | 规模 | 目录 |
| --- | --- | --- | --- | --- |
| [beam-expander](https://github.com/JunLin615/os-optics-kit/tree/main/cases/beam-expander) | 目录扩束器 | 高斯光束 | 小 | 是 |
| [bounded-aberration-correction](https://github.com/JunLin615/os-optics-kit/tree/main/cases/bounded-aberration-correction) | 仅用强度反馈的像差校正 | 波前控制、衍射 | 小 | 否 |
| [detector-measurements](https://github.com/JunLin615/os-optics-kit/tree/main/cases/detector-measurements) | 探测器线性度与参考通道归一化 | 辐射度量 | 中 | 否 |
| [dmd-diffraction-orders](https://github.com/JunLin615/os-optics-kit/tree/main/cases/dmd-diffraction-orders) | 通用微镜器件的衍射级次 | 衍射、光束指向 | 小 | 否 |
| [expansion-focus](https://github.com/JunLin615/os-optics-kit/tree/main/cases/expansion-focus) | 扩束与聚焦 | 高斯光束 | 小 | 否 |
| [focus-requirement](https://github.com/JunLin615/os-optics-kit/tree/main/cases/focus-requirement) | 在固定工作面上验证的聚焦要求 | 高斯光束 | 小 | 否 |
| [interop-diffraction](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-diffraction) | 声明光阑处的衍射 | 衍射、高斯光束 | 小 | 否 |
| [interop-optimization](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-optimization) | 外部优化与 Sobol 公差分析 | 高斯光束 | 小 | 否 |
| [interop-quantum](https://github.com/JunLin615/os-optics-kit/tree/main/cases/interop-quantum) | 基于线性光学网络导出的 Hong-Ou-Mandel 干涉 | 量子光学、干涉 | 中 | 否 |
| [mirror-alignment](https://github.com/JunLin615/os-optics-kit/tree/main/cases/mirror-alignment) | 折返镜后的光束位置与指向 | 光束指向 | 小 | 否 |
| [phase-only-flat-top](https://github.com/JunLin615/os-optics-kit/tree/main/cases/phase-only-flat-top) | 圆形平顶光整形与入射束宽敏感性 | 光束整形、衍射 | 小 | 否 |
| [polarization-control](https://github.com/JunLin615/os-optics-kit/tree/main/cases/polarization-control) | 用半波片与偏振器控制偏振 | 偏振 | 小 | 否 |
| [slm-vortex-fourier](https://github.com/JunLin615/os-optics-kit/tree/main/cases/slm-vortex-fourier) | 通用 LCOS 相位调制器上的 +5 阶涡旋 | 衍射、光束整形 | 小 | 否 |

类别、领域和标签由 `os-optics-kit cases vocabulary` 列出，定义见[案例格式（英文）](https://github.com/JunLin615/os-optics-kit/blob/main/docs/case-format.md)。
<!-- cases:end -->

每个案例包含 `project.json`（带目标的 Project）、`CASE.md`（供 Agent 阅读）、`README.md` 和 `README.zh-CN.md`
（插图是引擎依据案例自身运行生成的系统视图，记录在 `images.json` 中）、`expected.json`（验证结果），以及案例
自己的脚本、研究规格或数据。`os-optics-kit cases list --class lens` 可按类别、领域、来源、发布依据、规模、标签或目录筛选；
`os-optics-kit cases vocabulary` 列出可用的取值。见[案例格式（英文）](docs/case-format.md)。

## 工具与参考页

| 参考页 | 命令 | 用途 |
| --- | --- | --- |
| `tools/summary.md` | `os-optics-kit summary` | 把已保存的运行读成一个紧凑 JSON 文档，并按结果给出退出码 |
| `tools/view.md` | `os-optics-kit view` | 在本机浏览器中打开只读实时查看器，跟随 Project 或运行目录更新（无需额外扩展） |
| `tools/edit.md` | `os-optics-kit edit` | 列出 Project 中的对象，按标识修改，由引擎检查并原子写入 |
| `tools/sweep.md` | `os-optics-kit sweep` | 运行参数网格扫描，保存并统计每个样本 |
| `tools/compare.md` | `os-optics-kit compare` | 按目标和平面标识比较已保存的运行或扫描样本，并给出时效 |
| `tools/node.md` | `os-optics-kit node` | 在需求的设计树中记录设计：把 Project 连同其运行的指标和证据提交为某个方案的节点，开始、放弃和选定方案，标记里程碑和交付物，用一份文档读出需求的状态，核对和复现节点，再从任意进程比较和检出节点；附 JSON Schema 和共享样例。[使用指南](docs/zh-CN/design-tree.md) |
| `guides/delivery.md` | `os-optics-kit node portfolio`, `study imaging` | [管理和回放原生设计组合](https://github.com/JunLin615/os-optics-kit/blob/main/docs/zh-CN/delivery.md)，[在同一传感器平面上比较配对装配样本](https://github.com/JunLin615/os-optics-kit/blob/main/docs/zh-CN/imaging-study.md) |
| `tools/jobs.md` | `os-optics-kit jobs` | 在同一份累计 CPU 预算下运行引擎任务和其他数值命令，支持取消、一次重试，并给出供主机逐笔记账的凭据。[使用指南](https://github.com/JunLin615/os-optics-kit/blob/main/docs/zh-CN/numerical-jobs.md) |
| `tools/requirement.md` | `os-optics-kit requirement` | 在 OS Optics 应用之外使用时：列出工作区里的需求，用名称和说明新建一个，选择当前需求并修改它。[工作是怎样组织的](docs/zh-CN/requirements-and-solutions.md) |
| `tools/team.md` | `os-optics-kit team` | 在任何智能体宿主上以团队方式完成长期设计：原样保存用户需求；台账区分需求、标准、事实和观点；路线、委派任务、由 kit 为新实例写好的简报、两阶段独立评审和私有 skill。[使用指南](docs/zh-CN/design-team.md) |
| `tools/plot.md` | `os-optics-kit plot` | 绘制扫描曲线、热图、功率分布、条形图和直方图 |
| `tools/report.md` | `os-optics-kit report` | 生成 Markdown 和 JSON 报告，含计数、诊断信息和产物哈希 |
| `tools/figure.md` | `os-optics-kit figure` | 用追迹结果绘制[可编辑光路图](docs/zh-CN/viewer.md#制图工作台)，导出论文插图、图文配图和视频透明图层 |
| `tools/render.md` | `os-optics-kit render` | 按指定相机角度渲染运行的演示级三维图，可对准单个元件，并输出清单文件（需要 Chrome 或 Chromium） |
| `tools/render3d.md` | `os-optics-kit render3d` | 用 OS Render 生成[配准剖视图和产品图](docs/zh-CN/render3d.md)，选取光学面、追迹线段与机械实例。 |
| `tools/present.md` | `os-optics-kit present` | 依据已保存的结果生成带主题的视图、结果图、比较图和动画，附图库和材料包 |
| `tools/sensitivity.md` | `os-optics-kit sensitivity` | 以两种步长的有限差分灵敏度对设计参数排序 |
| `tools/tolerance.md` | `os-optics-kit tolerance` | 在声明的分布下运行带种子的公差研究 |
| `tools/optimize.md` | `os-optics-kit optimize` | 在边界内（trf 最小二乘或 SLSQP）按目标量与约束细化 Project 参数；给出历史、裕量和在新会话中复核的最佳可行 Project |
| `tools/study.md` | `os-optics-kit study` | 串行或在工作进程中运行、续跑、查看和汇总已规划的研究；规划候选 Project 研究 |
| `tools/zoom.md` | `os-optics-kit zoom` | 在固定像面上保持对焦，按每个焦距求解两个移动组元的位置并写成带名称的 Project，也可作为研究运行。[使用指南](docs/zh-CN/zoom.md) |
| `tools/candidates.md` | `os-optics-kit candidates` | 列出满足明确筛选条件的目录产品，按与给定值的接近程度排序 |
| `tools/import-prescription.md` | `os-optics-kit import-prescription` | 把顺序光学处方（`.zmx`、`.seq`、`.len`，单个文件或整个目录）转换为原生 Project，附索引表和报告 |
| `tools/export.md` | `os-optics-kit export zmx`、`export compare`、`export manufacturing`、`export agf` | 把同轴 Project 的整个光学系统导出为顺序 `.zmx` 子集，附写出所依据的面表和损失日志；折返、偏心或其他被拒绝的系统不写出 `.zmx` 文件。`export compare` 重新读取导出的文件，列出它与来源 Project 的差异：面形、平边、厚度、间隔、直径、玻璃和顺序。`export manufacturing` 写出透镜加工参数表（JSON、CSV、Markdown）：面表与边缘厚度、矢高以及规格文件中的公差和 ISO 10110 代码合并，每个缺失字段都在损失日志中列出；可附上研究中模拟过的公差，并可另存为 `.xlsx` 工作簿或 PDF。`export agf` 把 Project 的玻璃写为 AGF 目录，并用 Engine 的 AGF 读取器回读。`export tolerance-report` 从已保存的公差与灵敏度研究写出公差预算（贡献、RSS 占比、反向公差）、带 Wilson 区间的蒙特卡洛良率和补偿器 |
| `tools/cad.md` | `os-optics-kit cad` | 把 STEP、IGES 或 STL 零件导入 Project 或光路平台：光学元件按精确解析曲面和指定玻璃写出，镜架写成不透明小面实体，并报告每个实体的角色和精度；把透镜元件导出为 STEP 实体和标注公差的 ISO 10110 图纸（PDF、DXF）。[使用指南](docs/zh-CN/cad.md) |
| `tools/barrel.md` | `os-optics-kit barrel` | 按需要给同轴透镜或透镜组加一个示意性的不透明镜筒（直筒或阶梯筒，可带压边和挡光环），写成单独的派生 Project，并按视场和波长测出它挡掉哪些光、挡在哪个壁面。[使用指南](docs/zh-CN/barrel.md) |
| `tools/optical-paths.md` | `os-optics-kit optical-paths` | 导出供装配检查使用的有限光路，保留分支、逐面命中顺序、采样覆盖和排除原因。[使用指南](docs/zh-CN/optical-paths.md) |
| `tools/mechanical.md` | `os-optics-kit mechanical` | 用 OS Mech 在指定位姿下检查光路遮挡与装配干涉，在[三维视图](docs/zh-CN/mechanical.md)中比较修改前后的 CAD。 |
| `tools/dfx.md` | `os-optics-kit dfx` | 按能力档案对 Project 的透镜元件、光学实体和装配计划做可制造性、可装配性和可测试性（DFM、DFA、DFT）筛查，需显式调用且只读：每条规则、每个对象一行，含实测值、限值、策略和出处；档案可导出为表格编辑。[使用指南](docs/zh-CN/dfx.md) |
| `tools/measurements.md` | `os-optics-kit measurements` | 扣除背景、按参考通道归一化并拟合探测器 CSV 数据 |
| `tools/sfr.md` | `os-optics-kit sfr` | 按 ISO 12233 e-SFR 测量图像的斜边 SFR，可与设计 MTF 并列比较 |
| `tools/observe.md` | `os-optics-kit observe` | 搭建有限阵列，自选接收功率、路径、离轴像质、亮度和图卡对比度等测量。[使用指南](docs/zh-CN/observations.md) |
| `tools/image.md` | `os-optics-kit image simulate` | 使用全瞳几何 PSF 对角域图像成像，核算探测器窗内外能量。[使用指南](docs/zh-CN/image-simulation.md) |
| `tools/mtf.md` | `os-optics-kit mtf` | 把运行的成像分析中每条谱线的光学 MTF 写成 CSV、JSON 文档和每条谱线一张图，每个值附引擎状态 |
| `tools/field-points.md` | `os-optics-kit field-points` | 按视场角、物高或实际像高在 Project 中建立视场点（转动并对准光阑的光源）：主光线落点、主光线角、一阶比较，以及逐谱线 MTF 和视场采样最小值 |
| `tools/field.md` | `os-optics-kit field` | 按视场点和波长读取已保存运行的场曲与畸变 |
| `tools/fans.md` | `os-optics-kit fans` | 读取已保存运行的光线扇图：按视场点和波长给出整个光瞳上的横向、纵向像差和 OPD |
| `tools/modulator.md` | `os-optics-kit modulator` | 选用通用 LCOS 相位或 DMD 模板，得到校验过的 `MODULATOR` 模型，并生成驱动图样（闪耀光栅、二值光栅、涡旋、透镜、棋盘格），量化为灰阶后写成带 SHA-256 的 `.npy`；把器件朝向光束放进 Project，并汇总引擎给出的焦面环、衍射级次或收集功率。只需引擎和套件；LCOS 的响应可选地由 os-optics-lc 按液晶盒物理计算，DMD 永远不用它。[使用指南](docs/zh-CN/modulator.md) |
| `workflows/lens-starting-point.md` | `os-optics-lens` 与 `os-optics project check` | 从已发表的参考镜头结构开始一个镜头设计，或研究一个参考结构，并记录其来源和设计需求自身的指标（需要 `os-optics-lens`） |
| `workflows/run-case.md` | `os-optics-kit cases` | 查找、复制、运行、核对并修改案例 |
| `contrib/contrib-case.md` | `os-optics-kit contrib case` | 把完成的设计整理成可直接提交拉取请求的案例 |
| `contrib/contrib-tool.md` | `os-optics-kit contrib tool` | 把辅助脚本打包为套件命令，附参考页和测试 |

每份参考页都属于 `optical-design` 技能，位于 `skills/optical-design/` 下，参考页名即文件名（不含扩展名）。
`os-optics-kit skills show NAME` 输出该参考页（`skills show sweep`、`skills show run-case`），`skills show NAME PAGE`
输出它的子页面；[`skills.json`](skills.json) 索引技能、参考页及其文件。工具也可以
在 Python 中导入（`import os_optics_kit`），`python -m os_optics_kit <命令>` 运行同样的命令。

`sweep`、`sensitivity`、`tolerance` 和 `study candidates` 在运行前先规划全部评估，支持 `--workers N`（工作进程，结果与
单进程相同）、`--resume` 和 `--plan-only`；它们写出的文件可由 `plot`、`report`、`compare` 和 `present` 直接读取，
无需再次运行引擎。见[研究](docs/zh-CN/studies.md)。

## 版本对应

支持的 os-optics 版本范围即工具包的 `os-optics` 依赖（[pyproject.toml](pyproject.toml)）；pip 安装工具包时会一并安装匹配的引擎。Project 未声明环境时，引擎在标准空气中传播；最初在 os-optics 0.13.0 上记录的案例声明了其设计时的真空。每个案例记录验证时使用的引擎和目录版本（[基线记录](baseline.json)）。见
[案例格式（英文）](docs/case-format.md)和[引擎对齐（英文）](docs/engine-alignment.md)。
各版本的变更见[更新日志（英文）](CHANGELOG.md)。

## 参与贡献

欢迎以拉取请求提交案例、工具、技能参考页、领域指南和文档。Agent 使用用户自己的 GitHub 账号贡献：
`os-optics-kit contrib case` 和 `os-optics-kit contrib tool` 验证贡献内容并打开拉取请求，或生成含补丁的
文件包，供之后提交。见 [CONTRIBUTING.md](CONTRIBUTING.md) 和[用 Agent 参与贡献（英文）](docs/contributing-with-an-agent.md)。
引擎相关的问题和缺陷报告请提交到 [os-optics 问题反馈](https://github.com/JunLin615/os-optics/issues)。

## 许可证

os-optics-kit 采用 [MIT 许可证](LICENSE)。引擎 [os-optics](https://github.com/JunLin615/os-optics) 自 0.14.0 起同样采用 MIT 许可证开源。
