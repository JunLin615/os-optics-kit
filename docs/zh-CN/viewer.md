# 本地实时查看器

[os-optics-kit](../../README.zh-CN.md) · [English](../en/viewer.md) · 简体中文

`os-optics-kit view` 会在你的默认浏览器中打开一个轻量的本地只读页面：当你或编程 Agent 在本地修改原生 Project 文件或持续产出新的运行结果时，页面会自动跟随更新，让你实时看到光路和指标的变化。

查看器仅绑定本机回环地址（`127.0.0.1`），只需安装基础包 `os-optics-kit`（依赖 `os-optics>=0.20,<0.21`），**无需**安装 `[render]` 或 `[plot]` 扩展，**无需**下载 Playwright/Chromium，也**无需**任何云端账号。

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

## 制图工作台

在普通查看器或 Live 当前已计算的光路旁点 **制图**。打开时锁定屏幕上这一版结果。即使后台已经完成下一次计算，当前插图也保持不变。新计算完成后，点 **套用到新结果** 就能更新光路并复用版式。查看设计树里的历史节点时，可先打开该节点的检查页。

1. 选择 **论文插图**、**图文配图** 或 **视频叠图**。论文用 90 或 180 mm 栏宽，PNG 可选 300 或 600 dpi。图文宽度可选 1200 或 2400 像素。视频提供 1920 × 1080 或 3840 × 2160 透明图层，适合叠在深色画面上。工作台打开期间，每种用途各自记住最后一次设置的尺寸、线宽、黑白、透明和标注开关。截面、局部放大和文字位置由三种用途共用。**重置** 把当前这张图恢复为该用途的默认值，局部放大和文字也会一起恢复，其他用途的设置不变。
2. 选择截面和波长。XY 平面上的光路按俯视（从 +Z 方向看）绘制。倾斜的共面光路使用沿主光线确定的 UV 截面，版式文件保留截面基向量。柱面镜等系统可以把两张正交截面按同一比例上下排列。多组单波长入射角可以全部显示，也可按角度排序后均匀抽取 3 组或 5 组。共用一条光路的多个波长沿光路交替显示各自颜色。物方距离很长、透镜被挤得很小时，可用 **入射光长度** 只画第一个元件前的最后一段入射光。光线来自原始追迹，在截面上按正投影显示。
3. 在 **局部放大** 中选择元件，或跟踪一对边缘采样光线的实际交点。主图和放大图各有比例尺。交点位置只用于取景，焦距和像差请读计算结果。
4. 拖动图上文字，双击改名。可撤销、自动排布、调线宽或切换黑白。**保存版式** 会记录截面、元件标识、名称和文字位置。新计算结果用 **套用版式** 重新匹配。选择 **锁定机位** 可在连续画面中保留物理取景范围。新光路超出原范围时会提示重新取景。

浏览器可下载带可编辑文字的 SVG 和 PNG。嵌入应用时，PNG 和版式 JSON 通过宿主的保存窗口导出，SVG 用 **SVG 源码** 复制。

选择 **视频叠图** 时，**导出全部图层** 把屏幕上这张图的 `composite`、`optics`、`rays`、`labels` 四个 PNG 存为一个 ZIP，尺寸和原点相同。三个单独图层保留透明度，合成图按 **透明背景** 开关导出。空图层会跳过，页面会提示跳过了哪一层。不能保存 ZIP 的应用会逐张接收 PNG。**预览底色** 可在棋盘格、白色和深色之间切换，查看透明图放到不同底色上的效果，只影响预览，不写入任何文件。

在查看器内制图无需额外安装浏览器自动化工具。

### 批量制图

```sh
os-optics-kit figure RUN --out first-figure --language zh-CN --editor
os-optics-kit figure NEW_RUN --layout first-figure/paper.layout.json --out revision
os-optics-kit figure geometry_2d.json --preset all --layers --out media
```

命令行渲染使用 `os-optics-kit[render]` 和本机 Chromium。`--format html` 只打包离线编辑页，打开后才绘制。`--editor` 会在成图旁保留这份可编辑页面，内含当前的光学数据。对外发布时可直接取用 SVG 或 PNG。

输入可以是已有运行目录、查看器场景、`opensci.optical_section` 截面，或含 `sections` 的 JSON。直接传 Project 文件时需显式加 `--evaluate`，在临时目录中计算。多个输入共用一次浏览器启动，分别写到新目录的子文件夹中。`manifest.json` 记录来源摘要、尺寸、文件名和图层，并在 `omitted` 中列出未画出的部件：没有外形的部件（例如只以标记表示的探测器），以及图中光线没有到达的观测面。先叠元件，再叠光线，最后叠标注，各层保持同样的画幅和比例。没有共面截面的系统不能制图，错误信息会给出用 `os-optics-kit render` 绘制三维视图的命令。更多选项见 [制图命令](../../skills/optical-design/tools/figure.md)。

## 实况直播

`os-optics-kit view PATH --live` 把页面变成一场正在进行的光学计算的直播。画面中央是一个由自动导播调度镜头的精细 3D 光学平台，左侧每个设计（case）各有一个席位，并标出运行它的 Agent（或工作进程），右侧是计算结果，底部是一组仪表面板。每个设计各有一个浏览器式标签页，每个标签页都能展开该设计的版本历史。该模式需要显式开启，其他行为不变。

**两种布局。** 在独立的浏览器标签页中，实时页面就是这场直播，即*演示*布局。嵌入其他页面时，布局由宿主选择。OS Optics 工作台以演示布局打开它（即指挥中心），也可以切换到工程*工作区*；宿主没有指定布局时，显示的也是工作区：

- 一条工具栏：各设计的标签页（名称完整显示；放不下时标签页换到下一行，而不是被截断），以及镜头、保持视角、设计树、**诊断**与 AUTO 控件，使用工作台自己的字体、底色与分隔线；
- 设计（左）与结果（右）作为停靠在平台两侧的栏，从不覆盖平台，各自可收起为窄条；在窄框中（旁边停靠着对话），设计栏先以窄条出现（其标签页已写出名称），结果栏变为平台下方的一条。窄框太矮、放不下整条结果时，结果可以滚动（滚轮、触摸，或用 `Tab` 选中后按方向键），标题旁的**更多**和箭头指出还有内容的方向；引擎状态与达标数写在同一行，两者一起出现；
- 设计树停靠为一栏（窄框中为一条），旋转平台或点选标签页时保持打开，直到按 TREE 或 `Esc` 关闭；
- 点**诊断**可在平台下方展开会话历史（04）、命令、活动、速率和计数。关闭诊断后，光学平台恢复完整高度，活动光流也随之收起。窗口较矮时只显示一行仪表，其余可滚动查看；
- 没有品牌角，也没有离开工作台的链接；工作台浮动对话框遮住的框内区域保持空出。

你收起或展开的内容在该查看器页面的会话内保留。布局由宿主选择（见[嵌入](viewer-embedding.md)）。下列条目描述页面本身；品牌角、仪表面板与光流属于演示布局（在工作区中：诊断抽屉）。

```bash
# 一条命令：三个席位同时处理套件中的五个透镜案例
os-optics-kit live demo

# 你自己的工作：先打开直播页面，再以带实况数据的方式运行同一文件夹中的 Project
os-optics-kit view doublet-1.json --live
os-optics-kit live run doublet-1.json --out-dir run-1 --case doublet --case-title "Cemented doublet" --agent A1
```

第一次运行之前，页面会在舞台下方给出这条 `live run` 命令；如果打开页面时指定了单独的通道，命令中会带上 `--channel`。

### 演示

`live demo` 把套件案例库中的五个透镜案例复制到 `./os-optics-live-demo`：

- Sonnar 长焦镜头；
- 中波红外成像镜头；
- 非球面镜头；
- 消色差物镜；
- 三组元变焦镜头。

每个透镜是直播中的一个设计（`sonnar`、`mwir`、`aspheric`、`achromat`、`zoom`）。演示把这些透镜分给席位 A1–A3，打开直播页面并开始运行：

- **A1** 把 Sonnar 作为同一设计的三个分支运行：原样的设计（d 线）是根版本，F 线与 C 线从它出发（`--parent`），每条谱线再在自己的分支上修改并重跑一次。
- **A2 与 A3** 运行其余透镜：中波红外镜头重新调焦一次，非球面镜头运行一次（约 3 分钟），消色差物镜做一组调焦扫描，其间有一次回到较早的版本（一个分支），变焦镜头从 35 mm 变到 105 mm，其中一个位置运行两次（一次重试）。

每次运行都写出一个新的 Project 文件（在较早文件基础上做的一次 `edit`），且都是一次普通的 `live run --case`。无论文件名如何变化，一个透镜的标签页始终是同一个。

在空闲机器上整场演示约 6 分钟，机器繁忙时会更长。默认 `--max-heavy 4` 时，最多同时进行四个长时间运行，每个约占 1.2 GB 内存和一个 CPU 核。

| 目的 | 选项 |
| --- | --- |
| 减轻负载 | `--max-heavy 2` |
| 只演示 Sonnar | `--lenses 1` |
| 延长演示 | `--rounds 3` |
| 选择透镜 | `--case NAME`（可重复） |
| 演示你自己透镜的变体 | `--project P.json` |

`live demo` 在页面就绪时输出一行 JSON（`READY`，含页面 URL、各个设计与席位），在全部运行结束时再输出一行（`RUNS_ENDED`，每个设计的各次运行及其版本与尝试）。最后一个运行结束后，页面继续展示结果，直到按 `Ctrl-C`（退出码 130）；给出 `--exit-when-done` 时，演示在全部运行结束后停止页面（退出码 0）。输入被拒绝时退出码为 4。再次执行同一命令即可重新开始。

### `live run` 与实况通道

`live run` 就是 `os-optics project run --progress json`，只是把进度记录复制到一个实况通道，即运行目录之外的一个文件夹：

- **通道位置：** 位于工作区中的 Project（从 Project 所在文件夹向上，最近一个含有工作区记录 `.os-optics/current.json`、`.os-optics/VERSION` 或 `.os-optics/designs/` 的文件夹；[设计树](design-tree.md)与 OS Optics Agent 的工作区都有）使用工作区的通道 `.os-optics/live`，由该工作区的所有 Project 及其查看器共用。只允许在工作区内写入的运行（例如 Agent 在其沙箱 shell 中执行的命令）也能发布到这里，正在运行的查看器无需重启即可显示。该文件夹创建时仅你本人可访问（macOS 与 Linux 上权限为 0700；Windows 上沿用工作区的访问权限）。请勿将其纳入版本控制（在 `.gitignore` 中加入 `.os-optics/live/`）。不在工作区中的 Project 仍按 Project 所在文件夹，在你自己的缓存目录下各建一个通道：Windows 为 `%LOCALAPPDATA%\os-optics-kit\live`，其他系统为 `~/.cache/os-optics-kit/live`。某个文件夹之后被纳入新建的工作区时（例如先 `view P.json --live`、`live run`，再执行第一次 `node commit`），它保留原来的缓存通道，因此正在运行的查看器仍能显示之后的运行，各案例的版本也继续记录在同一处；`live case list --project P.json` 会给出某个 Project 所用的通道。环境变量 `OS_OPTICS_KIT_LIVE_CHANNEL` 为 `live run`、`live case` 与 `view --live` 替换这一默认位置；`--channel DIR` 优先于二者。
- **早期版本的通道：** 此前的版本对所有 Project 都使用缓存目录。它们发布的内容仍留在原处：若该通道存在，`live case list --project P.json` 会在 `earlier_channel` 中给出它，用 `view P.json --live --channel DIR` 或 `live case list --channel DIR` 即可读取。
- **移动或导入过的工作区：** 它的实况历史保留各次结果。查看器在工作区现在的位置、按相同的相对路径查找记录的运行，并仍用原来的检查判断它是否属于那次尝试：之后被另一次运行占用的目录显示为已被替换。旧文件夹只会被读取。在那里提交的运行（`node commit --run`）与移动前一样，把它的尝试关联到节点。复制时须保留文件的修改时间，OS Optics 的导入就是这样做的。
- **行为：** 它的输出、运行目录与退出码与 `os-optics project run` 完全相同，收到信号时也与该命令一样停止。通道无法写入时绝不会让运行失败：stderr 上给出一条警告，运行照常继续，只是不再直播。
- **输入：** `live run` 只读取一次 Project，并把这些字节登记为版本。引擎得到的是同一字节在 Project 所在文件夹中的一份私有副本（对 `NAME.json` 为 `.NAME.live-*.json`），运行结束时删除（被强行终止的 `live run` 留下的副本，由之后在同一文件夹运行的 `live run` 删除）。因此即使文件在此期间被编辑，运行计算的也正是所登记的版本，图案文件也仍从 Project 所在文件夹解析。引擎输出中出现该副本路径的地方，`live run` 改为输出你给出的路径。副本无法写出时（例如文件夹只读），引擎直接读取原文件，stderr 上给出 `LIVE_INPUT_UNPINNED` 警告：此时引擎启动前的编辑要到运行之后才能发现。引擎所计算的 Project（`RUN/project.json`）不是所登记的版本时，`live run` 给出 `LIVE_INPUT_CHANGED` 警告（注明版本与两个摘要），退出码仍是引擎的，该次尝试对其版本没有结果（`other-input`）。
- **运行目录：** 每个运行目录同一时间只有一个实况运行。若另一个实况运行仍在写某个运行目录，向它发起的 `live run` 会在写出任何内容之前以退出码 4 拒绝（`RUN_DIR_BUSY`）；请另给一个 `--out-dir`。在 Linux 和 macOS 上，`live run` 被强制结束而引擎仍在运行时同样拒绝；在 Windows 上，引擎随其 `live run` 一同结束，无论后者以何种方式结束。之后再向同一目录运行没有问题：较晚的运行取代较早的运行，后者的结果变为 `replaced`。
- **设计：** `--case ID` 指明这次运行所做的设计：页面上的一个标签页和一个席位。同一设计的每次修订都使用同一个 `--case`，不论 Project 文件叫什么名字。每个新设计使用自己的 `--case`；只有继续同一设计时才沿用已有的设计。`--case-title` 是它的显示名称（默认在首次运行时取 Project 的名称）。
- **对话：** `--session ID` 指明发布这次运行的对话。默认依次取环境变量 `OS_OPTICS_KIT_LIVE_SESSION`、OS Optics 工作台的 `DSH_OSO_ROOT_SESSION_ID`（团队助手所服务的对话）、工作台的 `DSH_SESSION_ID`；都没有时，运行不指明对话。它记录在尝试和新版本上（`session`）、新设计上（`created_session`）以及 `live case` 中，工作台据此让每个对话只看到自己的设计（见下文“在工作台中”）。id 为 1 到 128 个由字母、数字、`.`、`_`、`:`、`-` 组成的字符，以字母或数字开头：`--session` 给出其他值会被拒绝（`SESSION_INVALID`，退出码 4）；环境变量中不合规的值会被忽略，并给出 `LIVE_SESSION_IGNORED` 警告。若一次运行的父版本是另一个对话的当前版本（没有 `--parent` 或编辑记录指明它），会给出 `CURRENT_FROM_OTHER_SESSION` 警告并注明那个对话：请指明父版本，或为新设计使用新的 `--case`。
- **席位：** `--agent NAME` 指明发起运行的是谁，默认取环境变量 `OS_OPTICS_KIT_LIVE_AGENT`，调度程序可为每个工作进程设置一次。
- **备注：** `--label` 是对本次运行所属版本的简短备注，显示在版本历史中。
- **名称：** `--agent`、`--case-title` 与 `--label` 取 1 到 48 个可打印字符，其他值会被拒绝；默认名称会截短以适应长度。设计与版本的 id 为 1 到 64 个由 `a-z`、`0-9`、`.`、`_`、`-` 组成的字符，以字母或数字开头。版本 id 不能以 `.project` 结尾（这是版本的 Project 副本所用的文件名），否则会被拒绝（`VERSION_ID_INVALID`）。

早期版本的 `--stream-id` 与 `--project-name` 仍然可用，分别等同于 `--case` 与 `--case-title`。

直播页面读取通道，所以页面关闭或卡顿都不会拖慢运行；不经 `live` 的运行没有任何变化。只有当运行目录中保存的仍是该次尝试写入、并由其版本的 Project 内容计算得到的结果时，页面才会显示它。

### 设计的版本

一个设计是一棵版本树：

- **版本：** 设计的一份 Project 内容，按登记顺序为 `v1`、`v2`……（或用 `--version` 指定的 id）。若一次运行的 Project 内容与该设计的某个版本相同，它就是该版本的又一次尝试（重试），与文件名无关。版本登记后不再改变。
- **父版本：** 它所派生自的版本；根版本没有父版本。运行可用 `--parent VERSION`（id 或 `vN`）、`--parent-project FILE`（内容与该文件相同的版本）或 `--root` 声明。未作声明的运行取其编辑记录（Project 旁由 `edit` 写出的 `NAME.changes.json`）编辑前内容所在的版本；没有编辑记录，或编辑记录未作任何改动时，取该设计的当前版本，否则没有父版本。文件名、标题和时间从不决定父版本。
- **尝试：** 一次 `live run`，在整个设计内依次编号 1、2……。同一版本的多次尝试即为重试；同一版本的较晚尝试开始时尚未结束的尝试显示为已被取代（superseded）。
- **当前版本：** Agent 当前所依据的版本。每次运行都会把它的版本设为当前版本（`--keep-current` 时除外）；`live case current` 可直接设置。在页面上查看历史从不改变它。

当一次运行无法按要求登记时，`live run` 会在引擎启动之前以退出码 4 拒绝，并在 stderr 给出 JSON 错误：`PARENT_NOT_FOUND`（没有这个版本，或没有版本具有该 Project 内容）、`VERSION_CONFLICT`（`--version` 指定的版本内容不同）、`PARENT_IS_SELF`、`BASE_NOT_REGISTERED`（见下文）或 `RUN_DIR_BUSY`。对已有版本的重试若声明了与该版本记录不同的父版本，仍作为该版本的一次尝试运行，并给出 `PARENT_MISMATCH` 警告：版本从不改变。

编辑的起点可能还不是该设计的版本，例如对一个从未用 `live run` 运行过的文件所作的编辑：

- **编辑前的文件仍保存该内容：** 若编辑所依据的文件（编辑记录中的 `base.file`）仍是该内容，`live run` 会先把它登记为一个独立的版本，标为 `"registered_as": "base"`。这样的版本没有尝试、没有备注，也不会成为当前版本。它的父版本按同一规则由它自己的编辑记录确定，最多向前追溯 16 层：该设计的某个版本，或以同样方式登记的另一个基础版本。没有编辑记录的基础版本是根版本。若其编辑记录所依据的内容既不是该设计的版本、也无从获得，该基础版本没有父版本，`parent_basis` 为 `unknown`：它的来历未知。随后本次运行的版本以该基础版本为父版本（`edit-record`）。`BASE_REGISTERED` 警告列出以这种方式登记的版本。
- **编辑前的文件内容已变，但该需求的另一个设计保存着该内容：** 例如对另一个方案的设计中某个版本的编辑，而该文件在编辑之后被改写了。`live run` 把那个版本的一份副本登记为基础版本：它在本设计中没有父版本，`parent_basis` 为 `other-case`，`copied_from` 注明它复制自哪个设计的哪个版本。本次运行的版本以它为父版本（`edit-record`），`BASE_REGISTERED` 警告会列出这份副本。
- **编辑前的文件已不存在或内容已变，且没有设计保存该内容：** `live run` 在写出任何内容之前以退出码 4 拒绝（`BASE_NOT_REGISTERED`，注明设计、基础内容的摘要与文件以及该设计的版本）。请用 `--parent VERSION` 或 `--parent-project FILE` 声明父版本，或用 `--root` 开始一个新的根版本。由宿主自动播送或发布的普通运行不会被拒绝：它的版本没有父版本，`parent_basis` 为 `unknown`。

登记之后，`live run` 在 stderr 写出一行，Agent 可从中读到它得到的版本与尝试：

```json
{"live":{"case":"doublet","version":"v2","number":2,"parent":"v1","parent_basis":"edit-record","attempt":3,"created":false,"registered_bases":[],"channel":"CHANNEL","session":null}}
```

`parent_basis` 说明父版本是如何确定的（`root`、`explicit`、`edit-record`、`current`、`unknown`，或者对于从另一个设计复制来的基础版本为 `other-case`）；重试时 `created` 为 false；`registered_bases` 按从旧到新列出为本次运行登记的基础版本；`channel` 是通道文件夹；`session` 是所记录的对话（`null`：没有）。stdout 仍是引擎的输出。

属于某个需求的运行也在这一行写明它：`design`（需求的 id）、`solution`（运行所属的方案，需求已有方案时给出），以及宿主把进程绑定到某个工作副本时的 `variant`。在宿主之外，需求是 Project 文件所在工作区的当前需求。这样的运行得到结果后成为所属方案的一个节点，并在运行自己的输出之后，在 stderr 上再用一行说明这个节点：

```json
{"node": {"node_id": "5a1e...", "label": "s1·4", "solution": "s1", "requirement": "d-66dcbdce1ad4", "created": true}}
```

有没有需求，stdout 都一样。无法记录的运行在 stderr 上给出 `NODE_NOT_RECORDED` 警告，退出码不变（见[完成的运行自动成为节点](design-tree.md#完成的运行自动成为节点)）。

同一设计的连续修订，每次使用新的文件名：

```bash
os-optics-kit live run doublet-1.json --out-dir run-1 --case doublet --case-title "Cemented doublet"
os-optics-kit edit doublet-1.json --edits thinner.json --out doublet-2.json
os-optics-kit live run doublet-2.json --out-dir run-2 --case doublet
```

`doublet-2.json` 成为 `v2`，父版本为 `v1`（它的编辑记录指向 `v1`）。再次运行同一文件即为重试，是 `v2` 的第 3 次尝试：

```bash
os-optics-kit live run doublet-2.json --out-dir run-2b --case doublet
```

从较早的版本分出一个分支：

```bash
os-optics-kit edit doublet-1.json --edits wider-stop.json --out doublet-3.json
os-optics-kit live run doublet-3.json --out-dir run-3 --case doublet --parent v1 --label "wider stop"
```

一个 Agent 在同一通道上并行处理五个设计：

```bash
export OS_OPTICS_KIT_LIVE_CHANNEL="$PWD/live" OS_OPTICS_KIT_LIVE_AGENT=A1
os-optics-kit view sonnar.json --live &
os-optics-kit live run sonnar.json --out-dir runs/sonnar-1 --case sonnar &
os-optics-kit live run mwir.json --out-dir runs/mwir-1 --case mwir &
os-optics-kit live run asphere.json --out-dir runs/asphere-1 --case asphere &
os-optics-kit live run achromat.json --out-dir runs/achromat-1 --case achromat &
os-optics-kit live run zoom.json --out-dir runs/zoom-1 --case zoom &
wait
```

同一设计的多个分支也可以同时运行；由于每次运行都会移动当前版本，请为每个分支给出 `--parent`。

### 查看历史：`live case`

```bash
os-optics-kit live case list --project doublet-1.json
os-optics-kit live case show doublet --project doublet-1.json
os-optics-kit live case current doublet v1 --project doublet-1.json
os-optics-kit live case style doublet bench --project doublet-1.json
```

每条命令输出一个 JSON 文档。通道依次取 `--channel DIR`、`live run` 为 `--project P.json` 所给 Project 使用的通道、`OS_OPTICS_KIT_LIVE_CHANNEL`。

- `list`：通道中的每个设计，及其标题、当前版本、版本数、尝试数与正在运行的尝试数、参与的 Agent、最近一次尝试以及 `archived`（设计已有 12 小时没有任何活动时为 true）。
- `show CASE`：该设计的各个版本，及其父版本、子版本、编辑记录与尝试，另有一组文本行 `tree`。每次尝试给出状态（`running`、`finished`、`failed`、`cancelled` 或 `lost`）、`superseded`、运行目录与 `result`：`recorded`（运行目录中仍是该次尝试的运行）、`replaced`（现在是另一次运行）、`other-input`（其中的运行所用的 Project 内容不是该次尝试的版本）或 `none`。
- `current CASE VERSION`：把该版本设为当前版本，并输出之前的当前版本。
- `style CASE [auto|optical|bench]`：读取或设置页面绘制该设计的方式（见下文）。

未知的设计与版本以退出码 4 拒绝（`CASE_NOT_FOUND`、`VERSION_NOT_FOUND`）。

### 只画光学件，或放在实验台上：`live case style`

页面用两种样式之一绘制设计。

- `optical`：显示镜片、光阑、光线、像面与观测面，以及 Project 中建模的设备。镜头对准这些内容和射向第一个元件的光线。
- `bench`：加上实验室环境，即台面、导轨或支杆、镜座和光源外壳。它们只用于帮助理解场景，不在任何 Project 中，也不属于设计。

设计的初始设置是 `auto`，由设计自身的信息决定样式：标题与需求、声明的 `design_intent`、分束器、折叠光路的反射镜、建模的探测器与光束收集器，以及带像面的镜头结构。干涉仪默认放在实验台上。镜头无论有多少个视场光源，都只画光学件；信息不明确的设计也是如此。

需要另一种样式时，告诉助手即可，也可以自己设置：

```bash
os-optics-kit live case style expander bench --project expander.json
os-optics-kit live case style expander.json bench
os-optics-kit live case style expander --project expander.json
os-optics-kit live case style expander auto --project expander.json
```

设计可以用设计 id、Project 文件（首次运行之前也可以）或运行目录指定。命令输出设置 `setting`、实际样式 `style` 和理由 `why`；不给样式时只读取。已打开的页面在一秒内更新，锁定的视角、正在显示的运行和版本都不变。

每个设计各自保留设置，重启查看器后仍然有效。设置保存在通道中，与设计的记录分开：Project 及其哈希、运行和设计树都不变，也不重新计算。未知的设计以 `CASE_NOT_FOUND` 拒绝，未知的样式以 `SCENE_STYLE_INVALID` 拒绝（退出码 4）。

### 旧通道与未声明设计的运行

- 早期版本写出的通道（其中的 `streams/` 文件夹）以只读方式显示：每个旧工作流是一个设计 `~ID`，带有它的尝试，没有版本，其结果仍可校验。现在不再有任何程序写入 `streams/`。早期版本的查看器看不到本版本的运行：请同时更新查看器。
- 未给出 `--case` 的 `live run` 会加入其编辑记录所指版本所属的那一个设计；否则它的设计 id 由 Project 的名称与路径得出，与以前一样每个 Project 文件一个标签页。属于某个需求方案的运行按方案各自成为设计。设计属于创建它的那次运行所在的方案（没有记录方案的设计：属于它最早一个注明方案的尝试的方案）。运行只加入属于自己方案或不属于任何方案的设计；该文件的设计由另一个方案创建时，它对这个文件的运行另成一个设计（第一个方案保留该文件原来的设计，即使另一个方案曾用 `--case` 在其中运行过），所以每个方案的标签页显示自己的版本。Agent 应当给出 `--case`。
- `?stream=ID`（早期版本的审计链接）在存在设计 `ID` 时打开该设计，否则打开早期版本的工作流 `~ID`；`?stream=CASE/N` 指第 N 次尝试。

### 页面上

- **标签页：** 每个设计一个，按设计首次出现的顺序排列。页面打开期间，标签页从不移动或消失。它显示设计的状态、标题、最近一次尝试的 Agent（提示框中列出全部 Agent），以及当前在做什么（`v3 · trace 41%`、`2 runs in progress`）或最近的结果（`v3 4/5`、`v3 failed`）。左右方向键在标签页之间移动，Enter 或空格键选中。
- **较早的设计：** 在查看器启动前 12 小时内没有任何活动的设计会被归档（`live case list` 中它带有 `"archived": true`）。它没有标签页和席位，AUTO 也绝不会播出它，但仍可浏览：存在 N 个已归档设计时，标签栏末尾显示 **Earlier N**，列出它们的标题、Agent、最近活动时间与当前版本。按 Enter 或点击其中一项即打开它的版本树；在其中选中版本或尝试，即与其他设计一样作为历史锁定查看，AUTO 则回到正在进行的设计。已归档设计有新的尝试时，它重新获得标签页。
- **版本历史：** 每个标签页后的小按钮打开该设计的版本树：每个版本一行，子版本位于父版本之下，并以徽标标出当前版本、正在运行的尝试、正在播出的内容、最近的结果、Agent 以及版本的备注或编辑。每个版本下列出它的尝试（`a1 ✕`、`a2 4/5`、`a3 ⟳`、`lost`、`superseded`），各带一个指向其审计页面的链接。若某次尝试的运行目录中保存的是由其他 Project 内容计算的运行，该尝试没有结果：它显示为暗色并标为 `other input`，与 `replaced`、`not current` 一样。上下方向键在行之间移动，右左方向键展开、收起一行或进入其尝试，Enter 或空格键选中，Esc 关闭。
- **锁定与历史：** 点击标签页即可锁定该设计（镜头仍在运动）。在版本树中选中一个版本或尝试即可查看它：页面锁定该次尝试，标为 `v2 · a1 · history`，新的活动不会把它移走。点击 **AUTO** 交还导播选择。查看历史从不改变设计的当前版本。拖动可自由观察，停顿片刻后导播继续；要留在自己选的角度，点击**保持视角**。
- **运行中、迟滞或失联：** `live run` 存活期间每 5 秒写一次心跳，因此长时间运行无论引擎多久才报告一次进度，都保持为运行中。心跳超过 20 秒未更新时标为迟滞（仍在运行）。`live run` 进程已不存在，或心跳超过 60 秒未更新的运行为失联（lost），绝不会被播出。
- **镜头：** 导播会回到运营全景（席位、平台、结果），并推近拍摄特写：
  - 引擎计算时的镜片；
  - 编辑所改动的元件；
  - 结果到达时射向像面的光。每个结果在一个标签页里只这样播放一次。页面在该标签页中重新打开时（从工作台的对话返回，或刷新），直接显示光路已点亮的平台。
- **场景样式：** 设计只画光学件，或放在实验台上（见上文 `live case style`）。
- **光路展开**　计算期间，直轴镜组可以显示淡色示意光，折叠光路则等追迹结果返回后再点亮。光线沿本次运行已校验的轨迹，按几何路径长度依次经过各个反射点和分支点。各接收面在光线到达时点亮。镜片和光线在台面远近两端保持相同的对比度。
- **观测面**　主光路视图会略去只有次级光线到达的虚拟观测面。折叠光路中有多个用途未定的虚拟观测面时，查看器等追迹结果返回再显示对应的接收面。指定了测量目标的面和有产品型号的器件仍然可见。同一路径穿过非吸收测量面后继续到达另一接收面时，中途测量面显示为透明网格。实验台样式中的支架和底座用于辅助观察，工程、分析数据与追迹记录保持不变。
- **选择接收面**　在**结果 → 观测面**按 ID 切换。只有一个目标面或仅有一个观测面时自动选用该面。多个目标面或多个未指定目标的观测面默认显示总览，保留各面身份，不推定像面。实时视图链接可用 `?observation_id=out` 指定初始面，已有查询参数时追加 `&observation_id=out`。仅有一个观测面且没有采样光数据时，指定 ID 后才显示这些控件。页面按设计保留手动选择，切到新结果时按原 ID 匹配。**隐藏其他观测面**只改变显示。**正对平面**从 +N 一侧看向平面原点，**看背面**从 −N 一侧看向原点。已知局部坐标轴时，两种视角均保持 +V 朝上。再按**保持视角**可解除。没有追迹结果时也能选中暂未显示的面查看参考轮廓。
- **读取接收结果**　达标数针对整个工程已登记的目标。仅登记功率时，以中性色显示达标的功率目标数，像质和杂散光需另行取证。当前所选面在接收功率已知时显示功率。采样光的交点数按该面各谱线的记录统计，多个波长、分支或多次穿越可能共用一个发射样本。光路穿过多个监视面时，各面功率不能相加作为总能量。
  展开预览光点数可查看平面原点、局部坐标轴和预览光点中心。光点中心仅供取景，取所选面上预览标记的算术平均，再投影回该面。无光点时按平面原点定位，预览可能遗漏实际到达的光。**预览光路**可只显示抵达该面的预览路径，或选定其中一条及其上游分支。这些操作均读取原场景，不增加追迹，也不改变测量值。
  按 ID 选中有限观测面后，粉色点标出最多 128 条计入交点记录。可用**显示计入交点**关闭标记，也可为自动选中的面开启标记。实时视图合并读取该次已验证运行中此面所有采样谱线的计入记录，按保存顺序等间隔选取实际位置。不同记录可能重合，点的亮度与功率无关。没有相应预览光路时仍可显示交点，光路筛选只影响预览。该控件需要此面保存了计入交点的位置。
- **反射侧与镀膜**　在布局预览或已核验的运行回放中，先选部件，有成员或阵列单元时再选其 ID，最后选表面或面组。面板只列出 `traced: REFLECTED` 的项。`SURFACE_SET` 的正面、背面分别对应正法向侧和负法向侧，`FACET_SOLID` 则区分内侧和外侧。省略反射侧时会标出**默认**，表面取正面，面组取内侧。双面反射时，两侧共用镀膜，除非背面或外侧另有指定。
  面板显示镀膜的入射角范围及参照、波段和声明的反射率 R、透射率 T。有偏振数据时分别显示 s 和 p 分量。反射面的 R 可以为零。对于光谱表或角度相关的光谱表，只显示范围和依赖关系。缺少匹配的 Project 时，仅能查看场景中明确记录的反射侧和镀膜信息。查看这些信息不会改动运行记录或读数。
- **聚焦与反射**　查看器根据采样的瞳光线绘制光束轮廓，能呈现两个光学面之间的束腰。瞳光线停止采样后，主光线继续沿追迹轨迹显示。反射镜和棱镜处的光带按投影足迹衔接。定量读数请看结果栏。
- **任务进度**　演示布局的彩色连线沿舞台上方和两侧连接席位、方案标签与结果，任务结束后消退。工作区开启**诊断**后可以查看任务动效。
- **品牌角（演示布局）：** 左上角显示 OS Optics，并链接到 opensci-optics.com 与 GitHub；链接在新标签页打开，直播不受影响（嵌入时品牌角只保留名称，工作区布局中没有品牌角）。特写时它淡为标签栏左端的一行 OS Optics · opensci-optics.com（仍是链接），标签页位置不变；回到全景时面板与 GitHub 链接复原。
- **仪表面板（演示布局；工作区中为诊断抽屉）：** 最近的命令；每个席位一条活动轨迹（最近两分钟的引擎进度，并标出其命令与结果）；交互速率（每秒事件数，ev/s）及其最近五分钟的变化；运行计数。一个事件是页面实时看到的一次交互：一次运行或编辑的派发、一条引擎进度记录，或一次运行的结束（结果、失败或停止）。命令另有自己的列表、标记与总数（`Σ … cmd`）。页面跟随某个对话或需求时，不属于它的命令行和活动轨迹会像标签页一样注明来源（`未关联到对话`、`来自其他对话`、`早先的对话`）。在工作台中，仪表面板的高度随内容而定，最多约占画面高度的五分之一。
- **距上次调用的时间：** 没有运行、3 秒内也没有任何报告时，活动面板显示一个安静的脉冲和距上次调用的时间，`上次调用 12 秒前`，那次调用所在的席位标出 `上次调用`。3 分钟没有调用后脉冲停止闪动。页面无法得知智能体是在思考还是已经结束，因此只给出时间。
- **历史（04）**　横轴覆盖整个会话并缩放到可见宽度（最近一段没有超过一小时停顿的活动，最长 12 小时）：所有席位的事件合成一块面积；每次完成的运行是一个按达标情况着色的标记；运行成为的节点、里程碑与交付、每个方案的第一次运行和需求的开始也有标记；到目前为止最好的达标比例（没有目标时为脚本的最佳评价值）画成阶梯线；调用之间的空隙淡淡着色；右端是"现在"，并标出时间跨度（`0 – 42 min`）。悬停显示指针处发生了什么；点击运行或节点标记会选中那次尝试。查看器重启后窄带仍在（hub 从通道重建）。演示布局把会话历史放在命令、活动和速率上方，进入特写时收成一条线。工作区默认收起历史，点**诊断**即可查看。画面过窄或过矮时会自动隐藏。
- **结果：** 结果显示该运行的指标与点列图，即该运行自己的光瞳光线在像面上的落点；其各级父版本的结果保留在旁边，其他每个设计显示各自最新的结果。工程没有声明目标时，显示**计算完成 · 未设验收目标**（席位、标签页和版本树中为 `完成`），既不用达标的颜色，也不用未达标的颜色。后一次尝试仍在运行或已失败时，卡片改为显示**此前计算完成**。引擎对模型的判断在达标数下方单独成行：**超出模型适用范围**（光路仍照常显示），或**引擎状态：待定**。在其他位置（标签页、席位、各行、版本树、仪表面板），这样的达标数下方有一条点线，且不使用达标的颜色，悬停提示会写出引擎的说明。窗口较矮时，演示布局的结果可在其栏内滚动。
- **光束缺失：** 已完成的尝试若没有当前结果，结果旁会说明原因，**制图** 保持不可用并给出相同原因。`待验证`：结果仍在校验。`已被替换`：运行目录已被另一次运行占用，或目录已不存在。`输入不同`：该目录中的运行来自其他 Project 内容。`非当前`：运行未通过当前校验，并附具体原因（引擎或器件目录已更新、运行文件损坏、Project 无法读取等）。**复制命令** 给出一条 `live run` 命令，用记录的 Project 在新的运行目录中重新计算，成为一次新的尝试。请在终端运行，或把它交给助手。若运行前 Project 文件又有改动，命令会被拒绝（`VERSION_CONFLICT`），页面随后给出使用频道副本的命令。旧记录保持不变，页面本身不启动任何计算；在能执行重新计算的工作台中（见[嵌入](viewer-embedding.md)“重新计算”），**在应用中重新计算** 会请工作台执行，卡片会说明是否已开始、被拒绝（例如应用无权写入工作区）或失败。新运行开始后，旧卡片会指明它，**查看 a*N*** 可将其切换到台上；只有新运行自身的结果有效时，**制图** 才会对它开放。没有命令时，页面会说明其他做法：查看同一版本较新的运行、修正 Project，或用你自己的文件重新运行该设计。
- **固定全景：** 按 `D` 或点击 **DIRECT**，在导播镜头与固定全景之间切换。固定全景下镜头不会自行移动：结果在平台上原地点亮，并照常飞向结果栏；只有平台或窗口变化时才重新取景。它与锁定运行互不影响；`?camera=wide` 打开页面即为固定全景。该选择在当前浏览器标签页内保留（包括往返审计页面）。折叠光路中，逸出的采样光线有时在有限孔径以外很远处穿过观测面。自动取景优先显示光学系统，此时远端交点可能在画面外。主动切换到固定全景即可将它纳入画面。光路和交点统计保持不变。
- **保持当前视角：** 旋转、平移或缩放到想要的画面，再按 `H` 或点击**保持视角**（窄窗口中为图钉图标）。镜头停在那里，仍可由你继续旋转、平移和缩放，直到再次按下。光线、结果和面板照常更新，同一设计的新版本也在同一视角下显示，期间 AUTO 停留在该设计。解除后，镜头平缓回到导播镜头或固定全景，取决于**运镜**的状态。切换到另一个设计也会解除保持，因为它的平台需要重新取景。打开页面时默认不保持。
- **按键：** 按 `A` 在实时页面之内、直播画面之上打开正在播出的尝试的审计页面（即下文介绍的页面，地址 `/audit?stream=CASE/N`，例如 `/audit?stream=doublet/3`），页面带有 **← 返回实时视图** 按钮；点击它或按 `Esc` 即回到原样的直播画面（镜头、锁定的设计或尝试、自动选择和已打开的树都保持不变，页面不会重新加载）；按 `D` 切换固定全景；按 `H` 保持或解除当前视角；按 `F` 切换全屏。

### 任何智能体的工作：脚本、运行与查询

只要这项工作有了实况通道，任何智能体用引擎做的事都会显示在页面上，无需设置，也无需 OS Optics 宿主：Kit 向引擎注册了一个监视器提供者（入口点 `os_optics.monitor_providers`，`os_optics_kit.live.provider`），引擎在每次没有自带监视器的求值和命令时向它询问。在工作区打开过 `view --live` 后通道就存在（它会创建 `.os-optics/live`），或者由产品设置 `OS_OPTICS_KIT_LIVE_AUTO`；没有通道时什么也不写。在普通文件夹里（周围没有工作区），`view --live PROJECT` 会在你的用户缓存中打开这个文件夹自己的通道；此后这个文件夹及其直接子文件夹中的脚本、运行和查询都会送入这个通道。

- **脚本的求值**（`python opt_asphere.py` 中的 `os_optics.local.EvaluationSession`）：每个进程一次尝试，以脚本命名（`python opt_asphere.py`），每个脚本有自己的设计案例。它的活动轨迹实时显示求值（每秒最多 8 条记录），它的运行行给出次数和到目前为止的最佳结果（`120 次评估 · 最佳 3/4`）。如果 Project 声明了指标、但这次求值没有评估它们（脚本没有请求需求结果），就不算“0/4”：它计入次数，但不会成为最佳，也不在历史窄带上画台阶；在还没有任何求值评估过指标时，运行行只显示次数，提示中注明“目标未评估”。进程退出时尝试结束，并记下进程的退出码；如果最后一次求值失败而进程仍以 0 退出，尝试显示为失败（记为 4）。在 Python 3.11 中，调用首次求值后取得的 `sys.exit` 会开始跟踪最外层栈帧中的 `SystemExit`。如果脚本捕获它，之后又抛出新的 `SystemExit`，则以新异常的退出码为准。已有跟踪器（例如调试器）、调用首次求值前取得的 `sys.exit`（如控制台脚本）或单独抛出 `SystemExit` 时，退出码可能未知（`exit_code` 为 null，`exit_code_known` 为 false，显示为已完成），绝不记为 0；若最后一次求值失败，尝试仍为失败（退出码 4，`exit_code_known` 为 false，在 `live case show` 的树中显示为 `failed 4 (exit code unknown)`）。正常结束的脚本（包括捕获了 `SystemExit` 之后结束的）记为 0。以 `python -i` 运行（或设置了 `PYTHONINSPECT` 且输入来自终端，这同样会在脚本之后打开提示符）或在 REPL 中时，退出码是会话结束时的那个：提示符下 `SystemExit` 的退出码，否则输入正常结束时为 0；如果输入结束前的最后一条语句被 `KeyboardInterrupt`（Ctrl-C，或键入的 `raise KeyboardInterrupt`）中断，Python 随后因 SIGINT 终止，记为 130；之后再运行任何一条语句都会取消这一点，Python 3.13 的 REPL 在这种情况下以 0 退出。从 Python 3.14 起，各补丁版本在这种会话如何结束上并不一致：在 Python 自己显示的 `KeyboardInterrupt`（中断了提示符下的语句或 `python -i` 的脚本，或在提示符下按 Ctrl-C）之后，或在脚本之后的 REPL 提示符下执行 `sys.exit` 之后，交互会话的退出码记为未知，绝不记错。在 Python 3.12 之前，只有在调用 `sys.exit` 的同一条语句中观察到会话退出，才能确定退出码，否则未知，输入正常结束时也是如此。在交互提示符下发生的异常、在那里被捕获的 `sys.exit`，以及离开 `python -i` 所运行脚本的 `sys.exit`（包括该脚本运行的另一个文件中的），都不算退出码：会话在它之后继续。在笔记本、REPL 或以 `--evaluate` 启动的查看器中，一分钟没有求值后尝试即结束，下一次求值会开启新的尝试。脚本的 `multiprocessing` 工作进程共用它的这一次尝试；如果 `Pool` 终止了工作进程，而脚本自身没有求值，该尝试显示为已丢失。它不注册版本，也不会成为节点：脚本是探索。AUTO 不会把它放上舞台（它不指向工程）。
- **工作台之外的 `os-optics project run`** 得到与 `live run` 相同的实况：以其字节注册的运行、席位上的进度、经过验证的结果，需求下的运行成为其方案的节点。
- **查询**（`os-optics catalog …`、`schema`、`--help`、`results …`、`project check`，以及不在引擎上运行任何内容的 Kit 自身命令）各在通道的 `commands.jsonl` 中记为一行：命令面板列出它们（`命令`，附耗时），速率和 `Σ cmd` 总数计入它们，历史窄带画出它们。该文件达到 1 MiB 后改名为 `commands.1.jsonl`，取代更早的那一份，因此两个文件合起来保留最近的几千条。
- 在存在这种通道的地方，Kit 的分析（`sweep`、`sensitivity`、`tolerance`、`optimize`、`field-points`）也会被送入实况，而不只是在 `OS_OPTICS_KIT_LIVE_AUTO` 下。

没有提供者钩子的引擎保持现有行为：经由 `live run` 和工作台的运行、分析，仅此而已。实况从不改变任何数值、哈希或运行文件，其中的失败也从不中断工作。

### 在工作台中：当前需求

嵌入 OS Optics 工作台时，实时页面显示当前焦点对话所做的需求（需求、方案、节点和里程碑的含义见[工作是怎样组织的](requirements-and-solutions.md)）。工作台在完成证明后告知当前对话及其需求。一次运行属于哪个需求，以它运行时记下的为准，绝不依据时间、路径或名称推测。

- **范围：** 页面顶栏的一个选项决定列出哪些内容：**当前需求**（默认）或 **整个工作区**。工作区里其他需求的设计案例会被收起，选项的提示里写明收起了多少个。
- **只看本对话** 是范围选项旁的一个按钮：它筛选列出的内容，不是单独的一种范围。它把标签页、工位、泳道、命令行、设计树以及 AUTO 放上平台的内容，都收窄到焦点对话做过的部分。收窄后什么都没有时，一张卡片说明本对话还没有为本需求运行过任何内容。没有打开对话时，按钮不可用，并说明原因。没有需求的对话以打开筛选的状态显示。
- **整个工作区：** 每个需求显示为一张卡片，列出名称、需求说明的开头、最多四个方案及其状态、里程碑数和节点数、进行中的运行，以及最近一次工作的时间；工作区里有不属于任何需求的记录（早先套件那棵整个工作区共用的树）时，再加一张 **历史记录** 卡片。点开卡片就进入那个需求，用 **← 全部需求** 返回。这个视图只读。
- **方案：** 标签页、工位和活动泳道都按方案划分。方案的标签页显示它的标题或名称、它包含几个文件，以及它是已选定还是已放弃；它的版本历史列出这些文件。两个方案都运行过的文件，在每个方案下各是一个设计案例（见上文），所以它出现在两个标签页上，各有自己的版本。没有注明方案的运行（例如早先版本记录的）仍按上文所说的设计案例归组。`OS_OPTICS_KIT_LIVE_AUTO` 送来的分析（`sweep`、`sensitivity`、`tolerance`、`optimize`、`field-points`）运行时显示在其 Project 的设计案例上；研究说明用 `project` 或 `base_project` 指出这个 Project（`--base` 优先于它）。
- **等待中：** 当前需求尚未发布任何内容时，平台为空，上面有一张卡片“正在等待本需求的首次可视化”。其他需求的内容不会被播出，查看器自身的 Project 也不会被当作当前需求的内容显示，仪表面板的 **指标达成** 显示 `—`。第一次运行开始时即取代这张卡片。
- **参考结果：** 打开其他需求或其他对话的结果时，页面上方会一直显示一条横幅“参考结果，不属于本需求”（或“不属于本对话”）：它不能作为当前需求的证据。横幅上有返回的按钮。
- **对话是标签：** 每次运行、每个节点、每个方案都标明是哪个对话做的。一个对话接着做另一个对话的工作时，内容进入同样的方案；早先对话的版本仍留在版本树中，并标明来自早先的对话。
- **已归档的设计案例** 会为所属的需求重新获得标签页，因此一天后接着做时仍能找到自己的结果。
- **切换** 到另一个对话时，显示该对话的需求原来的样子。锁定与固定不会从一个对话带到另一个对话。

独立打开（在浏览器中 `view --live`）以及在不告知对话的工作台中，页面按上文所述显示通道中的所有设计。

`OS_OPTICS_KIT_LIVE_LOST_S`（秒，至少 5）缩短 `view --live` 判定无声运行失联的时间；它仅供测试使用。

### 调整直播外观

查看器在页面启动时读取 [live-appearance.json](../../tools/os_optics_kit/viewer/assets/live-appearance.json)。源码环境中，改完数值刷新页面即可预览。深浅两套主题独立设置。1 代表基准强度，台面的远处淡化默认关闭（0）。文件缺失或配置无效时沿用内置显示。

| 显示项目 | 配置键 |
| --- | --- |
| 主光线强度、线宽和瞳光线强度 | `axis`、`axisWidth`、`pupil` |
| 束内填色、边缘和焦点强调 | `body`、`rim`、`focus` |
| 光晕、反射亮点、动态脉冲和饱和度 | `halo`、`contact`、`pulse`、`saturation` |
| 远处淡化、孔阵对比和接触阴影 | `tableFade`、`tableContrast`、`shadow` |
| 玻璃反光、镜面高光和台面反光 | `glass`、`mirror`、`bounce` |

仪表单独读取 [live-instruments.json](../../tools/os_optics_kit/viewer/assets/live-instruments.json)。同一个参数可以在深、浅主题下取不同的值。调节仪表时，三维视图的材质和相机保持不动。

| 显示项目 | 配置键 |
| --- | --- |
| 活动和速率图的网格深浅 | `grid` |
| 活动轨迹的线宽与曲线下方的填色 | `curveWidth`、`curveFill` |
| 速率图的柱形明暗 | `bars` |
| 会话历史的线宽与填色 | `historyWidth`、`historyFill` |
| 任务动效的强度 | `flow` |

两份配置只调整显示。焦点位置、光线轨迹、图表读数和事件时序保持不变。运行 `python scripts/check_repo.py` 校验配置。安装引擎、Playwright 和 Chrome 后，运行 `python -m pytest tests/test_live_path_reveal_browser.py tests/test_live_instruments_browser.py` 检查两种主题下的实际画面。图表和舞台的颜色分别由 `live.css` 中的 `--cv-*` 和 `--gl-*` 变量管理。

## 设计树（`--tree`）

`os-optics-kit view ... --tree [DIR]`（可与 `--live` 同用，也可单独使用）会把工作区 `DIR` 的[设计树](design-tree.md)加入两个页面。省略 `DIR` 时：在宿主内用所绑定的工作区；否则从所查看文件所在的文件夹向上寻找最近的、其 `.os-optics/` 含有 `current.json`、`VERSION` 或 `designs/` 的文件夹；找不到时再从当前目录向上寻找，仍找不到则使用当前目录本身。查看器打开的树是当前需求的树（`current.json`，需已有节点），没有时是早先套件那棵整个工作区共用的树，再没有时是最新的、已有节点的需求的树；只有需求树的工作区与其他工作区一样可以打开。运行中的查看器会跟随当前需求：新需求有了第一个节点，或 `requirement use` 选定了另一个已有节点的需求时，页面会在大约两秒内换成该需求的树，无需重启查看器或刷新页面。在第一个节点出现之前，页面保持原来显示的树（在旧工作区中是整个工作区共用的树，页面上称为"历史"）。一棵树都没有的文件夹会被拒绝（`TREE_NOT_FOUND`，退出码 4），并给出产生第一个节点的步骤（"run its Project ('os-optics-kit live run <project.json>') or commit it ('os-optics-kit node commit <project.json>'), then start the viewer again"），`--tree` 也不能与 `--once` 同用。就绪记录会写明工作区及其 `tree_seq`。未使用 `--tree` 启动的查看器对 `/audit?node=…` 与 `/api/tree/…` 返回 `404`（`TREE_NOT_ENABLED`），也不会绘制 ◆ 节点链接。

```bash
os-optics-kit view designs/lens.json --live --tree          # 带设计树的指挥中心
```

- **在指挥中心里**，TREE 按钮打开设计树，先给出概要。树根是需求，显示名称、需求说明和当前状态。需求下面是各个方案，每个方案显示标题或名称、状态、节点数和里程碑数、最近一次工作的时间以及最新的指标。方案下面是它的里程碑；其余节点收成一行“N 个节点”，点开后就地展开。选定的方案和通向它的路径高亮显示，已放弃的方案变淡并折叠，从别的方案的某个节点开始的方案挂在那个方案下面，还没跑完的运行显示在所属的方案上。节点的标签由方案名和它在方案里的序号组成（`b2·3` 是 `b2` 的第三个节点），后面跟着提交说明；节点 ID 放在详情里。早先套件写下的树，分支显示为方案，每个节点都是里程碑。点击节点（或按 Enter）即选中它；选中状态在该标签页内保留。树下方的面板说明该节点将如何展示，并链接到与之关联的实况尝试；**Inspect ↗**（以及每一行的 ↗，和版本树中指向节点的尝试旁的 ◆）会打开 `/audit?node=<id>`，需求树里的节点为 `/audit?node=<id>@<requirement>`。点击 ◆ 同时在树中选中该节点；树里没有显示的节点在那里什么也不打开。指挥中心的 3D 舞台目前还不会绘制选中的设计树节点；**Inspect ↗** 会在 `/audit?node=<id>` 中打开该节点本身。在独立的浏览器标签页中，这些链接在新标签页打开；嵌入 OS Optics 工作台时（工作台不打开新窗口），它们在实时页面之内打开审计页面，**← 返回实时视图** 与 `Esc` 回到原样的设计树（见[嵌入](viewer-embedding.md#在实时页面内检查)）。
- **`/audit?node=<id>`** 是该节点的经典页面：场景、光线、功率账本与指标评估，均固定在该节点上。
- **只读。** 选择任何节点（无论新旧）都不会写入存储，也不会移动任何分支或 `HEAD`；预览在私有临时文件夹中构建。所有端点只接受 GET/HEAD。
- **大树立即打开。** 日志中节点多于 400 个的树，不等每个节点文件都读完就显示：摘要先取自提交事件（这时节点摘要带 `"pending": true`，还没有指标和附件角色），后台读取器从新到旧检查每个节点文件，树的状态在 `pending_nodes` 中给出还剩多少。读完后页面再完整读取一次摘要（事件流的重新同步原因为 `checked`）。你打开的节点总是被完整读取和检查。核对每个 Project 和附件仍靠 `node verify`。
- **关闭的面板不读取。** 设计树面板关闭期间，树有变化时它不读取范围文档；再次打开时读取一次。
- **脚本接口。** 实时页面上的 `window.OSOpticsTree`：`select(id, store)` 打开面板并选中该节点，返回 `true`；对面板不显示的节点（另一个需求的、范围之外的）返回 `false`，什么也不打开。`state()` 给出的信息中有 `opened`（面板已打开）和 `stale`（面板关闭期间树有变化）。

节点按以下三种来源中第一个成立的来源展示，信封会写明所用来源（`tree.render.source`），并在 `tree.render.tried` 中列出尝试过但未成立的来源及原因：

1. **`run`**：与该节点关联的实况尝试（其尝试记录或结束记录写明 `node_id`）的运行。要求该尝试已经结束，查看器将运行绑定到该尝试（`run_binding` 为 own），运行的清单就是节点归档的清单（节点归档了 `run.manifest` 时），且运行的 Project 就是节点的 Project（Engine 哈希与文件摘要一致）。结果是当前的计算运行。拒绝代码：`NO_LINKED_RUN`、`RUN_MISSING`、`RUN_UNREADABLE`、`RUN_REPLACED`、`RUN_PROJECT_MISMATCH`、`RUN_NOT_BOUND`、`RUN_NOT_CURRENT`。运行目录之后若有变化，会在一秒内被发现，节点随之重新解析。
2. **`archived`**：节点归档的查看器证据，即角色为 `viewer_scene_json`（场景文档）与 `viewer_snapshot_json`（快照或 `/api/snapshot` 信封）的附件；两者均可为 gzip 压缩（`.gz` 文件）。每个附件最多读取 64 MiB，大小与 SHA-256 须与节点所记一致，解压后最多 128 MiB，且只有当快照写明节点的 Project 哈希与场景内容哈希时才会使用。其快照 ID 为 `tree-<node16>-<sha12>`。拒绝代码：`NO_ARCHIVED_VIEW`、`ARTIFACT_MISSING`、`ARTIFACT_TOO_LARGE`、`ARTIFACT_CORRUPT`、`ARCHIVE_INVALID`、`ARCHIVE_PROJECT_MISMATCH`、`ARCHIVE_SCENE_MISMATCH`。
3. **`preview`**：节点的 Project（对象按哈希校验，相对资源文件放在其旁）作为几何预览展示，标记为 `TREE_GEOMETRY_PREVIEW`，绝不是计算结果。

| 端点 | |
|---|---|
| `GET /api/tree/state` | `tree_seq`、`head`、`refs`、各分支及其节点数、`node_count`、`rotated_segments`、`problems`；`requirement` 和方案的各个成员（见下文） |
| `GET /api/tree/scope?scope=S&design=ID&session=C&lineage=C&probe=1` | 一个范围所显示的各棵树，即 `groups`（见下文）；`probe=1` 不含节点摘要 |
| `GET /api/tree/refs` | `refs` 与 `head` |
| `GET /api/tree/nodes?after_seq=N&branch=B&limit=L&offset=O` | 在序号 `N` 之后提交的（`B` 分支上）可达节点，按时间先后排列，最多 `L` 个（默认 200，上限 1000）；`N` 为 0 时，没有提交事件记录的节点（引用被移到它们上面）排在最前，父节点在先，从第 `O` 个起；用 `more`、`next_after_seq`、`next_offset` 继续翻页 |
| `GET /api/tree/node/<id>` | 节点、摘要、`render`、`run_status`（关联的尝试）与链接 |
| `GET /api/tree/node/<id>/snapshot` | 节点的信封（也可用 `/api/snapshot?node=<id>`） |
| `GET /api/tree/node/<id>/scene?snapshot_id=S` | 固定的场景文档（被取代后返回 `409`） |
| `GET /api/tree/node/<id>/events` | 节点的事件流（也可用 `/api/events?node=<id>`） |
| `GET /api/tree/artifact/<sha256>` | 已存节点所记的附件（或资源文件），经大小与哈希校验 |

节点摘要（`nodes` 中的，以及 `/api/tree/node/<id>` 的）给出 `node_id`、`parents`、`message`、`t`、`project_hash`、`refs`、`branches`、`seq`、`commit_branch`、`changes`、`metrics`、`artifact_roles`、`archived_view`、`conversations`、`links`，以及树的方案和标记关于该节点的信息：

| 成员 | |
|---|---|
| `solution` | 节点所属的方案（它第一次提交时的分支），或 null |
| `ordinal`、`label` | 它在该方案上从 1 起的序号，以及 `<方案>·<序号>`（`b2·3`） |
| `milestone` | 它是不是里程碑：带有标记，或者是特意提交且没有撤回标记的 |
| `marks` | 它带有的标记：`milestone`、`delivery` |
| `auto` | 只由套件为完成的运行和研究自动提交记录时为 true |
| `note` | 它所带的、写了说明的标记中最新那条的说明（里程碑或交付的 `-m`），没有则为 null；面板按它显示里程碑 |
| `pending` | 大树的节点文件还没读到时为 true：摘要取自它的提交事件（见上文） |

`/api/tree/state` 还给出 `pending_nodes`，即大树还要读取的节点文件数（全部检查完为 0）。`/api/tree/state` 以及 `/api/tree/scope` 的每个分组都描述需求及其方案：

| 成员 | |
|---|---|
| `requirement` | `{"id", "name", "statement"}`；整个工作区共用的那棵树为 null |
| `solutions` | `node status` 打印的列表（name、title、status、reason、`from`、`head`、`nodes`、`milestone_count`、`milestones`、`last`、`metrics`、`conversations`），每个方案带 `running`：它进行中的运行（`attempt_key`、`label`、`session`、`started_at`、`activity`、`liveness`；最多 50 个） |
| `chosen`、`unassigned`、`counts` | 与 `node status` 相同 |
| `solutions_truncated` | 树的方案多于列表所能容纳的数量时为 true |
| `running` | 不属于任何已列出方案的进行中的运行 |

`/api/tree/scope` 的回答是 `{"scope", "design", "sessions", "fingerprint", "groups"}`。`scope` 为 `design`（一个需求，由 `design` 指定）、`workspace`（每个需求，工作区有整个工作区共用的那棵树时再加上它）或 `conversation`（对话 `session` 及其 `lineage` 提交的节点）。每个分组是一棵树：`store`、`design`、`title`、`historical`（整个工作区共用的那棵树）、`exists`、`listed`、`tree_seq`、`refs`、`head`、`node_count`、`truncated`、上面的各个成员，以及不带 `probe=1` 时的 `nodes`：不超过 2000 个节点的树给出每个节点摘要，否则给出最新的 2000 个（`truncated` 为 true）。所显示的内容可能有变化时，`fingerprint` 就会改变：一次提交、一个标记、一份方案记录、需求的登记信息、一次运行开始或结束。其他端点接受 `store=ID`（某个需求的树；`store=~` 为整个工作区共用的那棵树）和同样的范围参数；不在范围内的节点或树返回 `404`（`NOT_IN_SCOPE`）。拒绝消息使用需求和方案的说法：`STORE_NOT_FOUND` "not a requirement id"；`TREE_NOT_FOUND` "requirement ID has no node yet"，以及在只有需求树的工作区里请求 `store=~` 时的 "this workspace has no workspace-wide tree (History); its requirements' trees are store=<requirement id>"；`BRANCH_NOT_FOUND` "no solution 'B' (branch)"；`SCOPE_INVALID` "design= is not a requirement id" 和 "scope=design names its requirement: add design=<requirement id>"。

未知节点与分支返回 `404`（`NODE_NOT_FOUND`、`BRANCH_NOT_FOUND`），错误的查询参数返回 `400`。已存节点中若有字段不符合设计树契约（哈希不是 64 位十六进制、附件扩展名不符合 `[a-z0-9]{1,16}`、附件角色不符合存储的规则 `[a-z][a-z0-9_.-]{0,63}`、字段类型错误），返回 `422`（`TREE_OBJECT_CORRUPT`），并从 `nodes` 中略去；查看器绝不会用这样的值拼接路径。不是普通文件的存储文件一律不读取（`ARTIFACT_UNREADABLE`）。

**实时更新。** 页面自身的事件流（`/api/events`）在 `state` 与 `live` 之外还携带 `tree` 事件。第一个是 `{"kind": "hello", "store", "tree_seq"}`（`store` 是这棵树所属的需求，整个工作区共用的树为 `~`）。日志每新增一段，就发送 `{"kind": "events", "from_seq", "tree_seq", "events", "refs", "head"}`：持有 `from_seq` 的客户端应用它，并用 `/api/tree/nodes?after_seq=from_seq` 读取新节点。`{"kind": "resync", "reason", "tree_seq"}`，以及与客户端所持序号不同的任何 `from_seq`，都表示客户端应重新读取 `/api/tree/state` 与全部节点分页；每次重新连接时也一样。原因包括：`rotation`（日志轮转了一个分段）、`gap`（读到的序号不恰好是 `from_seq + 1` 到 `tree_seq`；查看器不认识的事件类型也计入）、`refs`（引用或 `HEAD` 的移动使本段中没有任何提交新增的节点重新可达，按 `after_seq` 翻页会漏掉它们），这三种紧跟在该段的 `events` 之后发送；以及单独发送的 `reset`（日志回退，例如工作区被恢复）、`unreadable`（日志无法读取）、`tree`（查看器改为显示当前需求的树，`tree_seq` 是新树的序号）和 `checked`（大树的后台读取器已读完每个节点文件，摘要已完整）。`/api/live/state` 在 `tree` 下给出设计树的状态，若尝试的记录写明了节点，其中的尝试也会给出 `node_id`。那里的设计案例、版本和尝试也写明所属的 `solution`（运行没有注明方案时为 null；早先套件只写了 `variant` 的记录，读作那个方案），设计案例还按从新到旧列出它的尝试所注明的各个 `solutions`。使用 `--tree` 时，`/api/live/state` 还在 `designs` 下列出工作区的需求：`id`、`name`、`statement`（以及登记信息中原有的 `title`、`spec`）。

## 页面展示内容

- **交互式 3D 光路与追迹光线** — 直接复用引擎自带的离线 3D 场景视图（零外部 CDN），明确区分光线分支数、可绘制光线数与观测面交叉记录数（完整兼容 `--ray-data summary` 与无观测面运行），底部附光线分支色标、功率与终止状态。
- **诚实的未计算工程几何** — 仅打开 Project 文件时，通过引擎标称布局接口解析目录元件与标称尺寸（无需执行光线追迹）；若个别元件缺少尺寸，会明确标注为示意占位几何，绝不以假尺寸冒充设计。
- **功率账本** — 不仅靠光线颜色示意，而是完整呈现总输入功率、残差、守恒状态、多通道堆叠比例条、各通道精确功率与单位，以及按元件展开的功率明细。
- **引擎代码的说明** — 提示、功率通道、光路终止原因和指标问题都用页面语言写明，旁边保留原始代码（如 `BULK_LOSS_UNKNOWN`、`UNTRACED_REFLECTION`），便于反馈问题。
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

- **`#app` 上的属性**（对应屏幕上的快照）：`data-revision`、`data-snapshot-id`、`data-status`（`ok`、`waiting`、`error`）、`data-result-mode`（`computed_run`、`stale_run`、`geometry_preview`）、`data-computed`、`data-freshness`（`CURRENT`、`HISTORICAL`、`UNDETERMINED`、`RUN_ONLY`，未检查时为空）、`data-project-hash`、`data-execution-outcome`、`data-requirement-outcome`、`data-power-available`、`data-power-conserved`（`true`、`false`，账本被隐去时为空）、`data-branch-count`、`data-geometry-only` 与 `data-drawable-ray-count`。每个属性都是快照中同名字段的值，字段为 null 时为空。`data-requirement-outcome` 取 `execution.requirement_outcome`；快照没有 execution 时（过期运行或几何预览）取 `target_summary.requirement_outcome`。
- **可见文本**：不适用的徽标会被隐藏**并清空**（`aria-hidden="true"`），页面文本中不会残留早先快照的结论。例如在过期运行上，DOM 中任何地方都没有「功率守恒」。

当前的 3D 画面（`iframe.engine-frame.active`）带有相同的 `data-snapshot-id`，`data-camera` 说明它沿用了上一画面的相机（`carried`）还是从引擎默认取景开始（`default`）。

## 在浏览器中检查已发布版本

在本仓库的检出目录中运行 `python scripts/released_viewer_check.py OUT_DIR --engine-version 0.14.0 --kit-version 0.5.0`：它把已发布的 wheel 安装到检出目录之外的全新环境，核对其 SHA-256 与 PyPI 一致，并在本地 Chrome 的同一页面中跟随已保存的运行、一次 Project 编辑和一次重新运行，每一步比对页面、`/api/snapshot` 与引擎 `results` 命令的结果，并要求页面把相机从一个修订沿用到下一个修订。`OUT_DIR` 中保存每项检查的 JSON 记录（`released-viewer-check.json`）、每个修订的截图、引擎输出与查看器日志；`--kit-source .` 改为检查本检出目录的构建。默认的 Project（`detector-measurements` 案例）不需要目录服务；`--input example:KIND` 使用目录产品，需要该服务。没有工作流运行它：发布后在需要检查的每个操作系统上（例如 Linux 与 Windows）手动运行。

脚本从不删除或覆盖不是它自己写入的内容。`OUT_DIR` 与 `--work-dir` 既不能是检出目录（或 `--kit-source`），也不能包含它或位于其中；二者不能相同，也不能一个位于另一个之中。比较前会解析 `..`、符号链接、目录联接（junction）以及 Windows 上的大小写；尚不存在的目录通过其最深的已存在上级目录比较，因此同一位置的其他写法（`\\?\` 前缀、管理共享）也能识别。`OUT_DIR` 必须是新目录或空目录，或者是本脚本此前写入的目录：脚本把它在其中写入的每个文件和目录记录在 `released-viewer-check-files.json` 中，之后再写入该目录时只删除这些条目。含有其他任何内容的目录，以及已存在且非空的 `--work-dir`，都会在删除或写入任何内容之前以退出码 4 拒绝。记录无法写入时（例如检查期间该清单被损坏）同样以退出码 4（`SETUP_ERROR`）结束。未给出 `--work-dir` 时，环境放在一个新的临时目录中，结束时删除（`--keep-work` 时保留）。

## 与其他命令的分工

- `os-optics-kit view`：面向日常设计迭代的**本地实时交互查看**（普通浏览器直开，零额外依赖）。
- `os-optics-kit view --embed`：在 OS Optics 工作台的 iframe 中显示查看器，参见[在工作台中嵌入查看器](viewer-embedding.md)。
- `os-optics view RUN --no-browser --snapshot DIR --views iso`：无需浏览器的静态系统视图导出。
- `os-optics-kit render` / `os-optics-kit present`：演示级高清出图、图库和幻灯片材料包。
