# 本地实时查看器

[os-optics-kit](../../README.zh-CN.md) · [English](../en/viewer.md) · 简体中文

`os-optics-kit view` 会在你的默认浏览器中打开一个轻量的本地只读页面：当你或编程 Agent 在本地修改原生 Project 文件或持续产出新的运行结果时，页面会自动跟随更新，让你实时看到光路和指标的变化。

查看器仅绑定本机回环地址（`127.0.0.1`），只需安装基础包 `os-optics-kit`（依赖 `os-optics>=0.15,<0.16`），**无需**安装 `[render]` 或 `[plot]` 扩展，**无需**下载 Playwright/Chromium，也**无需**任何云端账号。

## 快速开始

```bash
python -m pip install os-optics os-optics-kit

# 查看并实时跟随一个已保存的运行目录（3D 光路、功率账本、执行状态与指标评估）
os-optics-kit view run

# 查看原生 Project 文件（未关联运行结果时，仅展示标称几何预览）
os-optics-kit view project.json

# 同时关联 Project 与运行目录（自动跟踪新鲜度，绝不张冠李戴）
os-optics-kit view project.json --run run

# 在不修改原文件的前提下，于临时目录执行一次显式本地计算并查看
os-optics-kit view project.json --evaluate
```

常用参数：

- `--port PORT` / `--host 127.0.0.1` — 指定回环端口（默认由系统自动分配空闲端口；拒绝非回环地址）。
- `--project PROJECT.json` — 打开运行目录时，额外指定用于对比新鲜度的 Project 文件。
- `--configuration ID` — 当运行目录包含多构型时，指定查看某一构型。
- `--poll-interval SECONDS` — 文件变化轮询间隔（默认 `0.4` 秒）。
- `--no-open` — 只启动服务并在标准输出打印就绪 JSON，不自动弹浏览器。
- `--once` — 输出单次快照 JSON 后直接退出。

按 `Ctrl-C` 即可干净关闭查看器。

## 实况直播

`os-optics-kit view PATH --live` 把页面变成一场正在进行的光学计算的直播。画面中央是一个由自动导播调度镜头的精细 3D 光学平台，左侧是发起运行的席位（Agent 或工作进程），右侧是计算结果，底部是一组仪表面板。每个工作流各有一个浏览器式标签页。该模式需要显式开启，其他行为不变。

```bash
# 一条命令：三个席位同时处理套件中的五个透镜案例
os-optics-kit live demo

# 你自己的工作：先打开直播页面，再以带实况数据的方式运行同一文件夹中的 Project
os-optics-kit view project.json --live
os-optics-kit live run project.json --out-dir run --agent A1
os-optics-kit live run variant.json --out-dir run-variant --agent A2 --project-name "My lens"
```

### 演示

`live demo` 把五个透镜案例复制到 `./os-optics-live-demo`：

- Sonnar 长焦镜头；
- 中波红外成像镜头；
- 非球面镜头；
- 消色差物镜；
- 三组元变焦镜头。

它把这些案例分给席位 A1–A3，打开直播页面并开始运行：

- **A1** 以三条波长谱线运行 Sonnar，每条谱线再修改并重跑一次。
- **A2 与 A3** 运行其余透镜：中波红外镜头重新调焦一次，非球面镜头运行一次（约 3 分钟），消色差物镜做一组调焦扫描，变焦镜头从 35 mm 变到 105 mm。

每个工作流的第一次运行是镜头案例原样，或在它基础上做的一次 `edit`；之后的每次尝试都是在上一次的基础上做一次 `edit`。每次都是一次普通的
`live run`。

在空闲机器上整场演示约 6 分钟，机器繁忙时会更长。默认 `--max-heavy 4` 时，最多同时进行四个长时间运行，每个约占 1.2 GB 内存和一个 CPU 核。

| 目的 | 选项 |
| --- | --- |
| 减轻负载 | `--max-heavy 2` |
| 只演示 Sonnar | `--lenses 1` |
| 延长演示 | `--rounds 3` |
| 选择透镜 | `--case NAME`（可重复） |
| 演示你自己透镜的变体 | `--project P.json` |

最后一个运行结束后，页面继续展示结果，直到按 `Ctrl-C`；再次执行同一命令即可重新开始。

### `live run` 与实况通道

`live run` 就是 `os-optics project run --progress json`，只是把进度记录复制到一个实况通道，即运行目录之外的一个文件夹：

- **通道位置：** 默认按 Project 所在文件夹，在你自己的缓存目录下各建一个：Windows 为 `%LOCALAPPDATA%\os-optics-kit\live`，其他系统为 `~/.cache/os-optics-kit/live`。两条命令都可用 `--channel DIR` 另行指定。
- **行为：** 它的输出、运行目录与退出码与 `os-optics project run` 完全相同，收到信号时也与该命令一样停止。
- **席位：** `--agent NAME` 指明发起运行的席位，默认取环境变量 `OS_OPTICS_KIT_LIVE_AGENT`，调度程序可为每个工作进程设置一次。
- **设计名称：** `--project-name` 指明所做的设计，默认为 `project.json` 所在文件夹名，否则为文件名。
- **工作流：** `--stream-id` 与 `--label` 指明工作流；同一 stream id 的每次运行是它的下一次尝试。
- **名称：** `--agent`、`--project-name` 与 `--label` 取 1 到 48 个可打印字符，其他值会被拒绝；默认名称会截短以适应长度。

直播页面读取通道，所以页面关闭或卡顿都不会拖慢运行；不经 `live` 的运行没有任何变化。只有当运行目录中保存的正是该次尝试写入的结果时，标签页才会显示结果。

### 页面上

- **镜头：** 导播会回到运营全景（席位、平台、结果），并推近拍摄特写：
  - 引擎计算时的镜片；
  - 编辑所改动的元件；
  - 结果到达时射向像面的光。
- **平台上的光：** 某个运行的追迹光线尚未产生时，平台上的光是自由绘制的；追迹光线只来自该运行自己已完成、已校验的运行目录。
- **光流：** 席位发出的每条命令射向它的工作；光流把引擎的进度从席位送往它所运行的每个工作流；结果从平台飞向结果栏，再回到它的席位。
- **品牌角：** 左上角显示 OS Optics，并链接到 opensci-optics.com 与 GitHub；链接在新标签页打开，直播不受影响。特写时它淡为标签栏左端的一行 OS Optics · opensci-optics.com（仍是链接），标签页位置不变；回到全景时面板与 GitHub 链接复原。
- **仪表面板：** 各席位最近的命令；每个席位一条活动轨迹（最近两分钟的引擎进度，并标出其命令与结果）；交互速率（每秒事件数，ev/s）及其最近五分钟的变化；运行计数。一个事件是页面实时看到的一次交互：一次运行或编辑的派发、一条引擎进度记录，或一次运行的结束（结果、失败或停止）。命令另有自己的列表、标记与总数（`Σ … cmd`）。
- **结果：** 结果显示该运行的指标与点列图，即该运行自己的光瞳光线在像面上的落点；同一工作流先前的尝试保留在旁边。
- **锁定运行：** 点击标签页即可锁定该运行（镜头仍在运动）；点击 **AUTO** 交还导播选择。拖动可自由观察，停顿片刻后导播继续。
- **固定全景：** 按 `D` 或点击 **DIRECT**，在导播镜头与固定全景之间切换。固定全景下镜头不会自行移动：结果在平台上原地点亮，并照常飞向结果栏；只有平台或窗口变化时才重新取景。它与锁定运行互不影响；`?camera=wide` 打开页面即为固定全景。该选择在当前浏览器标签页内保留（包括往返审计页面）。
- **按键：** 按 `A` 打开当前运行的审计页面（即下文介绍的页面，地址 `/audit?stream=ID`），按 `Esc` 返回；按 `D` 切换固定全景；按 `F` 切换全屏。

## 页面展示内容

- **交互式 3D 光路与追迹光线** — 直接复用引擎自带的离线 3D 场景视图（零外部 CDN），明确区分光线分支数、可绘制光线数与观测面交叉记录数（完整兼容 `--ray-data summary` 与无观测面运行），底部附光线分支色标、功率与终止状态。
- **诚实的未计算工程几何** — 仅打开 Project 文件时，通过引擎标称布局接口解析目录元件与标称尺寸（无需执行光线追迹）；若个别元件缺少尺寸，会明确标注为示意占位几何，绝不以假尺寸冒充设计。
- **功率账本** — 不仅靠光线颜色示意，而是完整呈现总输入功率、残差、守恒状态、多通道堆叠比例条、各通道精确功率与单位，以及按元件展开的功率明细。
- **执行状态、完整性与新鲜度** — 清晰区分计算是否完成（`COMPLETED` / 触及预算的 `PARTIAL`）、模型适用范围、manifest 哈希校验以及结果新鲜度（`CURRENT` / `HISTORICAL`）。
- **指标达成与观测面物理量** — 逐条展示 `MET` / `UNMET` / `INDETERMINATE` / `NOT_APPLICABLE` 判定、实测值与声明范围，并在部分完成时给出有界区间和未追迹功率提示。
- **界面语言切换（EN / 中文）** — 点击右上角即可随时切换中英文界面，无需重启服务。

## 实时跟随与只读安全保证

- **严格只读**：绝不改写你的 Project 文件或运行目录，服务端拒绝所有写入类 HTTP 请求（`POST`/`PUT`/`DELETE`/`PATCH` 返回 `405`）。
- **单次原子快照绑定**：无论是磁盘读取还是浏览器渲染，3D 几何、光线、功率账本、执行状态与指标判定都按同一 `snapshot_id` 严格绑定（`/engine-view/<snapshot_id>/` 搭配前端双缓冲原子切换）。服务端绝不会把快照 B 的字节返回给请求 A 的链接（已淘汰时返回 `409 SNAPSHOT_SUPERSEDED`），也不会发布未通过 manifest 完整性校验的运行结果。引擎查看器代码（`/engine-assets/`）对所有快照都相同，独立于快照缓存提供；已被淘汰的场景或未能启动的画面会被放弃，页面在保留上一份已验证画面的同时，无需刷新即可前进到最新的有效快照。
- **观测面坐标只有一种参照系**：`quantities[].plane` 中的 `origin_mm`、`u_axis`、`v_axis` 与 `normal` 一律是应用所选配置后的设计坐标系位姿，与 3D 场景绘制观测面的位置一致，无论是仅 Project、匹配运行还是历史运行视图。附着在器件上的观测面保留 `pose_frame: DEVICE_LOCAL` 与 `device_id`，Project 中写下的局部位姿放在 `declared_pose`。
- **几何预览绝不冒充计算结果**：未关联运行结果的 Project 只展示几何布局并明确标注「未计算」；`--evaluate` 仅在启动时于临时目录计算一次，后续文件编辑不会反复触发重算。
- **过期结果不误标**：当 Project 修改后与关联运行不再匹配时，新鲜度立即转为「历史过期」，旧功率与光线会被隐藏，只展示新工程几何，直到新运行写入完成。
- **半写入容错与自动恢复**：当外部 Agent 正在写文件（JSON 截断或目录尚未写齐）时，页面会保持上一份有效快照并显示「等待写入」提示，写入完成后自动恢复更新。
- **视角保持不变**：新的修订（Project 编辑、新的运行、追迹光线变为仅几何再变回来）沿用你当前的相机视角绘制，无论你是否手动调整过视角。视图按钮、Fit 与 Reset 可按需重新取景。历史运行的仅几何视图从该运行的视图方向开始。

## Agent 可读取的状态

页面以两种方式说明当前显示的内容，二者都与 `GET /api/snapshot`（其信封中的 `snapshot`）一致：

- **`#app` 上的属性**（对应屏幕上的快照）：`data-revision`、`data-snapshot-id`、`data-status`（`ok`、`waiting`、`error`）、`data-result-mode`（`computed_run`、`stale_run`、`geometry_preview`）、`data-computed`、`data-freshness`（`CURRENT`、`HISTORICAL`、`UNDETERMINED`、`RUN_ONLY`，未检查时为空）、`data-project-hash`、`data-execution-outcome`、`data-requirement-outcome`、`data-power-available`、`data-power-conserved`（`true`、`false`，账本被隐去时为空）、`data-branch-count`、`data-geometry-only` 与 `data-drawable-ray-count`。每个属性都是快照中同名字段的值，字段为 null 时为空。
- **可见文本**：不适用的徽标会被隐藏**并清空**（`aria-hidden="true"`），页面文本中不会残留早先快照的结论。例如在过期运行上，DOM 中任何地方都没有「功率守恒」。

当前的 3D 画面（`iframe.engine-frame.active`）带有相同的 `data-snapshot-id`，`data-camera` 说明它沿用了上一画面的相机（`carried`）还是从引擎默认取景开始（`default`）。

## 在浏览器中检查已发布版本

在本仓库的检出目录中运行 `python scripts/released_viewer_check.py OUT_DIR --engine-version 0.14.0 --kit-version 0.5.0`：它把已发布的 wheel 安装到检出目录之外的全新环境，核对其 SHA-256 与 PyPI 一致，并在本地 Chrome 的同一页面中跟随已保存的运行、一次 Project 编辑和一次重新运行，每一步比对页面、`/api/snapshot` 与引擎 `results` 命令的结果。`OUT_DIR` 中保存每项检查的 JSON 记录（`released-viewer-check.json`）、每个修订的截图、引擎输出与查看器日志；`--kit-source .` 改为检查本检出目录的构建。没有工作流运行它：发布后在需要检查的每个操作系统上（例如 Linux 与 Windows）手动运行。

脚本从不删除或覆盖不是它自己写入的内容。`OUT_DIR` 与 `--work-dir` 既不能是检出目录（或 `--kit-source`），也不能包含它或位于其中；二者不能相同，也不能一个位于另一个之中。比较前会解析 `..`、符号链接、目录联接（junction）以及 Windows 上的大小写；尚不存在的目录通过其最深的已存在上级目录比较，因此同一位置的其他写法（`\\?\` 前缀、管理共享）也能识别。`OUT_DIR` 必须是新目录或空目录，或者是本脚本此前写入的目录：脚本把它在其中写入的每个文件和目录记录在 `released-viewer-check-files.json` 中，之后再写入该目录时只删除这些条目。含有其他任何内容的目录，以及已存在且非空的 `--work-dir`，都会在删除或写入任何内容之前以退出码 4 拒绝。未给出 `--work-dir` 时，环境放在一个新的临时目录中，结束时删除（`--keep-work` 时保留）。

## 与其他命令的分工

- `os-optics-kit view`：面向日常设计迭代的**本地实时交互查看**（普通浏览器直开，零额外依赖）。
- `os-optics view RUN --no-browser --snapshot DIR --views iso`：无需浏览器的静态系统视图导出。
- `os-optics-kit render` / `os-optics-kit present`：演示级高清出图、图库和幻灯片材料包。
