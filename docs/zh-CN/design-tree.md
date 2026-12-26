# 设计树

[os-optics-kit](../../README.zh-CN.md) · [English](../en/design-tree.md) · 简体中文

`os-optics-kit node` 把设计记录在工作区内的设计树里。每个需求（要设计的东西）有一棵自己的树，位于
`.os-optics/designs/<id>/`。一个节点（node）保存一个 Project、它的父节点、相对第一个父节点改了什么、该 Project
一次运行的指标及其来源（provenance）、评估所用的引擎和目录，以及归档的文件（例如运行证据）。方案是一条有名字的
节点线（`s1`、`asphere` ……），代表满足需求的一种做法。里程碑是标记为值得人看的节点。这些词的含义见
[工作是怎样组织的](requirements-and-solutions.md)；本页是这条命令的参考。每条命令都是一个只读写文件的进程：编码
Agent、脚本或人都可以记录基线、开始新的方案、比较它们，之后再从新的进程检出其中一个，无需运行查看器或服务。

## 安装与入口

`python -m pip install os-optics-kit` 安装此命令。`commit` 和 `checkout` 用引擎 `os-optics`（随套件安装）加载
Project 并计算其哈希；`node --help` 以及每个子命令的 `--help` 不会导入引擎。

```text
os-optics-kit node commit P.json [--branch SOLUTION] [--parent REF|HEAD|none]... [-m MSG]
    [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID] [--no-mark] [--mark delivery]
    [--prescription FILE [--physical-parent SHA256]... [--architecture LABEL]]
os-optics-kit node lineage
os-optics-kit node status [--solution NAME]
os-optics-kit node solution start NAME [--from REF|requirement] [--title T]
os-optics-kit node solution list [--workspace DIR]
os-optics-kit node solution status NAME active|abandoned|chosen [--reason TEXT]
os-optics-kit node solution title NAME TITLE [--workspace DIR]
os-optics-kit node mark REF milestone|delivery [-m MSG]
os-optics-kit node unmark REF milestone|delivery [--workspace DIR]
os-optics-kit node verify [REF] [--solution NAME] [--no-engine] [--all-nodes] [--repair]
os-optics-kit node reproduce REF [--keep DIR]
os-optics-kit node log [REF] [--all] [--graph] [--limit N]
os-optics-kit node show REF [--project]
os-optics-kit node diff A B [--metrics-only]
os-optics-kit node checkout REF --out P.json [--overwrite]
os-optics-kit node ref BRANCH NODE [--expect OLD]
os-optics-kit node gc [--dry-run] [--grace 1h]
os-optics-kit node layout docked|floating|minimized [--reason TEXT]
os-optics-kit node schema tree|node|event|artifact [--workspace DIR]
```

每条命令都接受 `--workspace DIR` 和 `--requirement ID|none`。`--solution` 是 `commit --branch` 的另一种写法：
方案和它的分支是同一个东西。

### 命令使用哪棵树

工作区是包含 `.os-optics/` 的目录。`--workspace DIR` 指定它；不指定时，取当前目录及其各级父目录中最近的一个含有
`.os-optics/current.json`、`.os-optics/VERSION` 或 `.os-optics/designs/` 的目录，都没有则取当前目录。在这个
工作区里，命令按下面的顺序决定用哪棵树：

1. 宿主为进程绑定的需求（OS Optics 应用为每个对话绑定一个需求），工作区也取宿主给出的那个；
2. `--requirement ID` 指定的需求；`--requirement none` 指整个工作区共用的那棵树 `.os-optics/`，它是引入需求之前
   的套件写下的；
3. 工作区的当前需求，记在 `.os-optics/current.json`
   （见[在应用之外使用](requirements-and-solutions.md#在应用之外使用)）；
4. 整个工作区共用的那棵树，只要它里面至少有一个节点：早先套件留下的工作区照原样可用，不移动任何文件。

以上都没有时，`commit` 和 `solution start` 会新建一个需求（用 Project 或工作区文件夹的名字命名，说明为空），把它
设为当前需求，并在结果的 `requirement_created` 中说明；除 `schema` 和 `layout` 外，其他命令都以 `TREE_NOT_FOUND`
拒绝。工作区里有需求但没有当前需求时，同样以 `TREE_NOT_FOUND` 拒绝，并列出这些需求：用 `os-optics-kit
requirement use ID` 选一个。在宿主内，`--requirement` 指向绑定需求之外的需求时以 `REQUIREMENT_HOST_OWNED` 拒绝。

宿主为对话绑定一个需求的同时，也绑定其中的一个方案。在这样的进程里，不带 `--branch` 的提交写入这个方案；`HEAD`、
`node log`、`node show` 和 `node diff` 的默认引用以及 `--parent HEAD` 都指这个方案自己的那条线：它最新的节点，
在它还没有节点时，则是它开始的那个节点。从需求本身开始、还没有节点的方案，日志为空。换一个需求或方案要用宿主
自己的工具，而不是这些命令（见[对话](requirements-and-solutions.md#对话)）。

每条命令在 stdout 打印一个紧凑 JSON 文档（`"status": "COMPLETED"`）并以 0 退出；拒绝时在 stderr 打印
`{"error": {"code", "message", ...}}` 并以 4 退出（命令不接受的参数为 `BAD_ARGUMENT`）。`node show --project` 打印 Project 本身，`node schema X` 打印
JSON Schema。

## 目录布局

需求的树根是 `.os-optics/designs/<id>/`；早先套件写下的、整个工作区共用的那棵树，树根就是 `.os-optics/` 本身。
两者布局相同：

```text
<树根>/
  design.json                     需求的登记信息：名称、说明、以前的说明（只有需求的树才有）
  VERSION                         {"schema":"os-optics-kit.tree","schema_version":1}
  lock                            字节锁文件（内容无关紧要）
  objects/ab/<project_hash>.json  规范化的 Project 字节；ab = 前两位十六进制数字
  nodes/<node_id>.json            不可变的节点文档
  refs/heads/<solution>           节点 ID 加换行：该方案最新的节点
  refs/HEAD                       "ref: refs/heads/<solution>"（符号引用）或一个节点 ID（分离状态）
  solutions/<name>.json           每个方案一份不可变的记录：标题、从哪里开始、由谁开始
  marks.jsonl                     追加写入的标记：方案的状态和标题，节点的里程碑和交付标记
  provenance.jsonl                每个节点由谁提交，每次提交一行
  artifacts/cd/<sha256>.<ext>     归档的字节（运行证据、资源文件、你自己的文件）
  events.jsonl                    当前事件段
  events/<first_seq>.jsonl        轮转出去的事件段（20 位的首个序号）
  tmp/                            同一卷上的暂存区；tmp/intent.json 是未完成的引用更新

.os-optics/current.json           工作区的当前需求和方案，供在宿主之外使用
```

文件夹和文件名里仍然用 “design” 这个词（`designs/`、`design.json`、形如 `d-...` 的标识），因此已有的工作区不需要
转换。新建的树在第一个方案有了第一个节点之前没有 `refs/HEAD`；此后 `HEAD` 指向的总是一个存在的方案。

对象、节点和附件都不可变，并以内容命名：对象以 Project 的引擎哈希（`osc1`，`ProjectDocumentV2.content_hash()`）
命名，附件以其字节的 SHA-256 命名，节点以其 `identity` 块的 SHA-256 命名。对象就是运行写成 `RUN/project.json` 的
规范形式（键排序、缩进、末尾换行）。每次读取都会校验读到的内容；字节与名称不再相符的文件以
`TREE_OBJECT_CORRUPT` 拒绝，节点引用但已不存在的文件以 `TREE_OBJECT_MISSING` 拒绝。

节点（`os-optics-kit.tree.node`，版本 1）的成员为 `schema`、`schema_version`、`node_id`、`identity` 和
`recorded`。`identity` 包含 `parents`、`project`（`hash`、`sha256`、`size`）、`edit`（`message`、`base`，以及
`changes`：每个改动字段一个 RFC 6901 `pointer` 和可读的 `path`）、`metrics`、`engine`（`version`、`build_id`）、
`catalog`（`pinned_version`、`active_version`、`active_sha256`）、`artifacts` 和 `resources`。`recorded`（时间、
主机、进程、套件版本）不在参与哈希的 identity 中，因此同一次提交做两次，只要引擎构建和目录相同，无论在哪台机器上，得到的 `node_id` 都相同。

方案和它的分支是同一个东西：分支 `refs/heads/<name>` 指向该方案最新的节点。方案名只用小写字母，这样两个名字在
不区分大小写的磁盘上也不会冲突：`[a-z0-9][a-z0-9._-]*`，最多 63 个字符，不含
`..`，不以 `.`、`.lock` 或 `.tmp` 结尾，不是 Windows 设备名（`con`、`nul`、`com1` ……），不是 `head`，也不是 64 位
十六进制数字。其他名字以 `BRANCH_NAME_INVALID` 拒绝。

## 完整示例：一条基线和两个方案

记录一条基线，附上其运行的指标和一份说明：

```bash
os-optics project run baseline.json --out-dir run-baseline
os-optics-kit node commit baseline.json -m "baseline" --run run-baseline --artifact note=notes.md
```

```json
{"status": "COMPLETED", "node_id": "5f0c...", "created": true, "ref_updated": true, "branch": "s1",
 "solution": "s1", "label": "s1·1", "milestone": true, "marks": ["milestone"], "old": null, "parents": [],
 "project_hash": "8a41...", "changes": 0, "metrics": 3, "artifacts": 4, "resources": 0, "seq": 1,
 "requirement": "d-66dcbdce1ad4",
 "requirement_created": {"id": "d-66dcbdce1ad4", "name": "baseline", "created": true}, "workspace": "..."}
```

在还没有任何记录的工作区里，第一次提交会新建一个需求和它的第一个方案。方案名取自 `--branch`，没有给出时叫
`s1`，`refs/HEAD` 指向它。`label` 由节点所在的方案和它在方案里的序号组成（`s1·1` 是 `s1` 的第一个节点）。用这条
命令提交的节点是里程碑。不给 `--parent` 时，提交的父节点是所在方案最新的节点；`--parent none` 产生一个根节点。
需求的名称和说明用 `os-optics-kit requirement set --name NAME --statement TEXT` 填写。

在副本中修改一个半径，运行并提交到 `s1`；再从该节点开始两个方案：

```bash
os-optics project run radius.json --out-dir run-radius
os-optics-kit node commit radius.json --branch s1 -m "L1 S1 radius 51.5 mm" --run run-radius
os-optics-kit node solution start cand-a --from s1 --title "Biconvex L1"
os-optics project run cand-a.json --out-dir run-a
os-optics-kit node commit cand-a.json --branch cand-a -m "biconvex L1" --run run-a
os-optics-kit node solution start cand-b --from s1 --title "LCOS blaze"
os-optics project run cand-b.json --out-dir run-b
os-optics-kit node commit cand-b.json --branch cand-b -m "LCOS blaze" --run run-b
```

`solution start` 登记方案并说明它从哪里开始；它的第一次提交接在那个节点之后。在宿主之外，新开始的方案同时成为
工作区的当前方案（`"current": true`），所以随后不带 `--branch` 的提交会写到它上面；早先套件那棵整个工作区共用的
树没有 `current.json`，这时改为让 `HEAD` 指向它。在宿主之内，对话仍留在它所绑定的方案上：输出为
`"current": false`，另有 `bound`（所绑定的方案）和 `next`，`next` 说明这一点，并指出宿主的 `requirement` 工具
（操作 `solution`），用它开始一个方案并让对话转到这个方案上。在宿主之外，如果新方案不是下一次提交的去处（所在需求
不是当前需求），也会给出 `next`，其中写明写入它的 `node commit ... --branch NAME`。

改一个半径就是改一个字段：第二个节点的 `changes` 恰好只有一个指针，例如
`/optical_models/0/model/surfaces/0/radius_mm`。用相同的 Project、指标、附件和说明重复一次提交，会返回同一个
`node_id`，并带 `"created": false`，不写入任何内容。它仍会获取一次工作区锁，因此若该节点的提交在写入引用之后被中断，
会先补完该事务（补写其事件，在 `recovered` 中报告），重复提交才报告成功。

查看和比较：

```bash
os-optics-kit node log --all --graph --limit 50
os-optics-kit node show cand-a
os-optics-kit node diff cand-a cand-b
os-optics-kit node diff s1 cand-a --metrics-only
```

`log` 列出从 `REF`（默认 `HEAD`；`--all` 时从每个分支）可达的节点，子节点在父节点之前，每个节点给出 `node_id`、
`label`、`parents`、`project_hash`、`message`、`t`、`refs`、`milestone`、`marks`、`auto`（只由套件为完成的运行和
研究自动提交时为 true）、`kind`（这类节点为 `run` 或 `study`，否则为 null）及其指标数量。`--limit N` 最多列出最新的
N 个，`truncated` 给出还剩多少个。每次完成的运行都是一个节点，所以在用过一段时间的树上请给出 `--limit`。
`--graph` 另给出 `edges`（`[child, parent]`；带 `--limit` 时只含列出的节点之间的边）、各分支头和 `HEAD`。
`show` 打印节点、指向它的引用和一个 `verification` 块：它重新计算对象、每个附件和每个资源文件的哈希并逐项报告，
因此损坏的数据块不会导致失败，而是直接可见；其中 `metrics` 项（`ok`、`problems`）不借助引擎检查指标确属该节点：来源块指向节点的 Project，归档的运行记录写明该 Project 以及来源块中的引擎输入和结果哈希，归档的
清单按 SHA-256 列出归档的记录和结果（指标文件则须写明节点的 Project）。`diff A B` 给出 Project 的改动及其取值
（`project.changes`：`pointer`、`path`、`before`、`after`）、并排的指标，以及增加和移除的附件。

引用（`REF`、`A`、`B`、`NODE`）可以是 `HEAD`、方案名（指它最新的节点）、节点 ID，或至少 6 位十六进制数字的唯一
前缀（`REF_AMBIGUOUS` 会列出候选），后面可跟 `~N` 表示沿第一父节点回退 N 步（`s1~2`）。方案名优先于前缀。已经
开始但还没有节点的方案不能当引用用（`REF_NOT_FOUND`），`s1·3` 这样的标签也不能：标签是给人读和引用的。在命令
里请给出节点 ID（`node status` 和每次提交都在标签旁给出它），或者用 `~N` 从方案最新的节点往回数。

从新的进程检出一个候选，再运行它：

```bash
os-optics-kit node checkout cand-a --out picked/project.json
os-optics project run picked/project.json --out-dir run-picked
```

`checkout` 校验节点、其对象（SHA-256 和引擎哈希）以及每个归档附件，把 Project 写到 `--out`，把资源文件写在它旁边，
并移动 `HEAD`：`REF` 是方案名（或 `HEAD`）时指向该方案，否则指向节点 ID（分离状态）。在宿主之外，检出一个方案
还会把它设为工作区的当前方案。已存在且字节不同的 `--out`
会被拒绝（`OUTPUT_EXISTS`），除非给出 `--overwrite`；字节相同则没问题。检出从不需要原来的运行目录：证据就在树中。
其输出给出 `node_id`、`project_hash`、`out`、`resources` 以及它校验过的证据文件数。

`node ref BRANCH NODE` 创建或移动一个分支；`--expect OLD` 使其成为比较并交换（`--expect none`：该分支必须尚不
存在）。`commit --expect-head ID` 对提交所移动的分支做同样的检查。如果其间有另一个进程移动了该分支，命令以
`REF_CHANGED`（`expected`、`actual`）拒绝，且不写入任何内容；读取新的头节点后再做决定。不带 `--parent` 的提交
期望分支仍在它读取时的位置，因此两个进程向同一个方案提交时不会相互覆盖：其中一个得到 `REF_CHANGED`。两个进程
用 `--branch` 给出同一个名字，各自为一个新方案做第一次提交时，两边都会成功：后到的那个改用下一个空闲的名字
（`cand-a-2` ……），在结果的 `solution` 中给出，原先要的名字写在 `renamed_from` 中。只有这种情况会改名。带
`--expect-head` 的提交、向宿主所绑定方案的提交、不带 `--branch` 的提交（写默认方案）以及套件为完成的运行自动做的
提交，都得到 `REF_CHANGED`，不会改名：重试时接着写这个方案。

提交结果里有两个成员说明节点所处的位置。`forked_from`（`{"node", "solution"}`）：一个既没有记录也没给 `--parent`
的方案，第一次提交接在了 `HEAD` 所指的节点之后。`shared_with`：节点最早是在另一个方案上提交的（同一个状态又提交
到第二个方案），这时标签用的是那个最早的方案。

## 方案

方案是一条有名字的节点线，自己有一份小记录 `solutions/<name>.json`：标题、从哪个节点开始（没有则从需求开始，它的
第一个节点是根节点）、由谁在何时开始。这份记录不会被改写。

```bash
os-optics-kit node solution start asphere --from s1 --title "Custom asphere"
os-optics-kit node solution list
os-optics-kit node solution status s1 abandoned --reason "length floor reached"
os-optics-kit node solution status asphere chosen
os-optics-kit node solution title asphere "Custom asphere, 2 elements"
```

- `solution start NAME [--from REF|requirement] [--title T]` 登记方案；它的分支在第一次提交时出现。输出为
  `{"solution", "requested", "renamed", "from", "title", "requirement", "current"}`。名字已被占用时不会拒绝，而是
  加上后缀（`asphere-2`、`asphere-3` ……）：`solution` 是实际要用的名字，`renamed` 为 true。两个参与者在同一时刻
  用同一个名字开始方案，各自得到自己的那一个。
- 向一个还没有记录的名字提交，会自动登记这个方案，所以没有先执行 `solution start` 也不会被拒绝。这样的提交不给
  `--parent` 时接在 `HEAD` 指向的节点之后。
- `solution status NAME active|abandoned|chosen` 记录状态。`abandoned` 必须给 `--reason`，节点全部保留。选定的
  方案最多一个：选定另一个时，原先选定的那个回到 `active`。
- `solution title NAME TITLE` 给方案换一个标题。`solution list` 按从旧到新列出全部方案，给出 `status`、`reason`、
  `from`、`head`、`nodes` 和 `registered`。

早先套件写下的树没有方案记录。它的方案从已有内容读出：每个分支，以及提交事件或来源记录里提到的每个分支，
`main` 也在内。节点属于它第一次被提交时所在的方案。在有新的提交写入之前，不会回写任何东西。

## 里程碑与标记

标记是追加到树旁边 `marks.jsonl` 里的一行行记录，节点本身不会为了带上标记而被改写。

```bash
os-optics-kit node mark asphere delivery -m "delivered"
os-optics-kit node mark 3f9a2c milestone -m "meets the spot target"
os-optics-kit node unmark 3f9a2c milestone
```

- `milestone`（里程碑）：值得人看。用 `node commit` 提交的节点就是里程碑，除非给出 `--no-mark`。套件为完成的运行
  或研究自动记录的节点，在被标记之前不是里程碑。早先套件写下的树里，每个节点都是里程碑。
- `delivery`（交付）：交出去的那个节点。`node commit --mark delivery` 在提交的同时加上它。两者都会给出
  `criteria_changes`（见下一节）。
- `unmark` 撤回标记。原来的那一行仍留在文件里；同一个标记以最新的一行为准。`gc` 保留每个里程碑，方案被退回到
  它之前时也一样；`node unmark REF milestone` 解除这种保留。
- 里程碑的说明（`node status` 里的 `message`，树面板里的注记）取它所带的、写了说明的标记中时间最新的那一条，
  没有就用节点的提交说明。

### 验收标准改了什么

加上 `delivery` 标记时，套件会把交付节点现在的评判标准与该需求最初的评判标准作比较。答案本来就在树里：每个节点保存了
运行的指标及其界限，节点的 Project 保存了目标，提交说明写明了原因。例如，束腰半径 1 % 以内没有达到，换成了光束半径
2 % 以内：

```json
"criteria_changes": {
  "targets": [{
    "id": "waist", "change": "absent",
    "criterion": {"metric": "waist_radius_x_mm", "observation_id": "collimated", "target_value": 1.0,
                  "tolerance_rel": 0.01, "unit": "mm", "plane": {"...": "..."}},
    "nodes": [{"node_id": "...", "label": "s1·2", "message": "judge the radius on the plane",
               "added": [{"id": "expanded_radius", "metric": "beam_radius_mm", "tolerance_rel": 0.02, "...": "..."}]}],
    "original_result": {"value": 1.5, "unit": "mm", "status": "FAIL", "node_id": "...", "label": "s1·1"}}],
  "conditions": [], "planes": []}
```

| 字段 | 含义 |
| --- | --- |
| `targets[].change` | `changed`：标准有改动，`changes` 列出 `path`、`before`、`after`（界限、指标、所在平面、平面孔径）。`absent`：交付的设计不再包含这条标准，或没有为它评估指标文件里的这项指标；`criterion` 是原来的标准 |
| `targets[].nodes` | 在交付节点所在的线上，改动发生在哪些节点，以及它们的说明。`message` 为 null：该节点只由运行自动记录，没有留下原因。`added`：去掉这条标准的同一步里新增的标准 |
| `targets[].original_result` | 按原标准的结果：前后测量的是同一个量时，用交付值对照原来的界限；否则取最近一个按原标准评估过的节点。数值不精确时为 `UNKNOWN` |
| `conditions` | 自首次评估以来，系统孔径和光源的改动 |
| `planes` | 两个设计都有的目标，其平面移动了多少 |
| `unread` | 读不出来的节点数；没有则不出现 |
| `studies` | 仅当需求的历史中有[公差研究](studies.md#带补偿的公差研究)节点时出现：交付节点所在线上最新的公差研究与第一个公差研究在评判标准上的差别（见下表） |

一条标准从该需求任一方案中第一个评估它的节点算起，直到交付节点为止。收紧的标准和放宽的标准一样列出。只用来引导搜索的
`assumed_...` 目标，以及在原有目标之外新增的目标，不列出。在 Python 中：`tree.mark(REF, "delivery")["criteria_changes"]`。

公差研究评判设计的不只是目标：还有良率目标（规格中的 `yield_goal`）、所求解的补偿，以及方法（被扰动的参数及其分布、样本数、
所选目标、生成器、取值方式、物理误差分组）。其节点存档了研究的 `summary.json`，因此这些也会比较，连同样本在所研究的 Project
中依据的标准：该 Project 所写的所选目标（`method.acceptance`，因此在后一次研究之前放宽的界限也会列出，例如
`method.acceptance.spot_radius.maximum`），以及系统孔径和光源（`method.conditions`）。随机种子不比较：换一个种子只是从同样的
分布中抽取另一组样本。未写 `stage` 的良率目标即 `as_built` 目标。例如良率目标从 95 % 变为 85 %：

```json
"studies": [{
  "id": "tolerance", "change": "changed",
  "changes": [{"path": "yield_goal.pass_fraction", "before": 0.95, "after": 0.85}],
  "nodes": [{"node_id": "...", "label": "s1·3", "message": "95 % is out of reach without a focus adjustment"}],
  "study": {"node_id": "...", "label": "s1·3", "message": "...", "same_project": true},
  "original_result": {"node_id": "...", "label": "s1·3", "same_project": true, "samples": 20, "yields": {"as_built": {
    "passes": 18, "samples": 20, "fraction": 0.9, "wilson_95": {"low": 0.699, "high": 0.972}, "status": "UNKNOWN"}}}}]
```

| 字段 | 含义 |
| --- | --- |
| `studies[].change` | `changed`：`changes` 列出 `path`（位于 `yield_goal`、`compensation` 或 `method` 之下）、`before` 和 `after`；`absent`：交付节点所在线上没有公差研究，`criterion` 是第一个研究的标准 |
| `studies[].study` | 线上最新的研究，以及它研究的是否就是交付的 Project（`same_project`） |
| `studies[].nodes` | 线上标准发生变化的研究节点及其消息 |
| `studies[].original_result` | 补偿和方法（含验收标准和条件）与原来相同、样本数不限（`samples`）的研究中，先取交付工程本身的研究，再取交付路线上的研究，然后取样本最多者（样本数相同时取最新的；至少是第一个研究本身）的良率，按阶段给出：`as_built`（所有请求样本中的 PASS）或 `compensated`（已求解样本取补偿后的结果，其余取装配结果；锁定焦点研究取联合判定），取原良率目标的阶段，没有目标时两者都给。有目标时，Wilson 95 % 区间整体不低于目标为 `PASS`，整体低于目标为 `FAIL`，否则为 `UNKNOWN`。以 `--zero-tolerance` 运行的研究没有良率（`reason`） |
| `studies_unread` | 无法读取的研究结果（文件缺失或损坏），仅当另有可读的公差研究时出现；历史中没有可读公差研究时，回答与没有研究结果时相同（`node verify` 会报告该文件） |

## 完成的运行自动成为节点

运行结束并得到结果、且属于某个需求时，套件会自己把它提交到所在的方案：父节点是该方案最新的节点，运行证据一并
归档，不加里程碑标记。这种提交的来源记录带有 `"auto": true` 和 `"kind": "run"`。

- **哪些运行。** 经过套件的运行：`os-optics-kit live run`，把运行送到实时页面的产品的 `os-optics` 命令（OS Optics
  应用就是这样；`OS_OPTICS_KIT_LIVE_AUTO`），以及这类产品里的 `edit --run`（它不打印节点行：它的节点是
  `node status` 里该方案的 `last`）。在这类产品之外直接用引擎自己的 `os-optics` 命令启动的运行并不知道设计树：用
  `node commit P.json --run RUN_DIR` 把它记下来。
- **哪个需求。** 在宿主内：进程所绑定的需求和方案，并且只记录 Project 位于所绑定工作区之内、写在对话自己工作
  文件夹里的运行。Project 在所绑定工作区之外的运行（套件自带的案例，别处的文件）不成为节点，即使它的 `--out` 在
  工作区之内也一样；它照旧显示在实时页面上。在宿主之外：Project
  文件所在工作区（从 Project 所在文件夹往上，最近的一个含有 `.os-optics/current.json`、`.os-optics/VERSION` 或
  `.os-optics/designs/` 的文件夹）的当前需求及其当前方案，与在哪个目录下启动命令无关。不在任何工作区里的
  Project、所在工作区没有当前需求的 Project，以及所在工作区只有早先套件那棵整个工作区共用的树的 Project，都不会
  自动记录。
- **哪些结果。** 运行以 0 到 3 退出，执行结果为 `COMPLETED` 或 `PARTIAL`，并且运行目录里是它开始时那份 Project
  内容的运行。目标没有达到并不妨碍成为节点。失败、取消和已过期的运行不会被提交。带配置的 Project（变焦研究写出的
  Project）的运行，以及引用了树无法归档的文件的 Project 的运行，也不记录：没有节点行，也没有警告，只在尝试的
  结束记录里留下一条原因 `node_skipped`（`{"reason": "CONFIGURATIONS" | "RESOURCE_UNSUPPORTED", "message"}`）。
  成为节点的运行，其结束记录写明节点（`node_id`）；在需求还没有方案时就开始的运行，结束记录还写明节点去了哪个
  方案（`solution`），实时页面据此把这次运行显示在该方案下。
- **节点行。** 运行在自己的输出之后，用 stderr 上的一行说明它的节点：
  `{"node": {"node_id", "label", "solution", "requirement", "created"}}`。`live run` 和产品的 `os-optics` 打印的是
  同一行，stdout 保持引擎打印的原样。如果该方案最新的节点已经记录了同样的内容，`created` 为 false：运行返回那个
  节点，不增加任何东西。
- **提交失败不会让运行失败。** 退出码不变。`live run` 在 stderr 上打印
  `{"warning": {"code": "NODE_NOT_RECORDED", "message", "reason"}}`：`reason` 是拒绝代码（运行完成后按了 Ctrl-C 则为 `INTERRUPTED`），`message` 的结尾是手动
  记录这次运行的命令，带有真实路径：`os-optics-kit node commit <Project> --run <run>`（研究则为
  `--artifact study.result=<summary>`），在宿主之外还有写明运行所属位置的 `--workspace W --requirement ID --branch
  S`，以及 `--no-mark`，因为自动记录的节点不是里程碑。尝试的结束记录把同一条警告保存为 `node_warning`。产品的
  `os-optics` 只打印引擎打印的内容，所以在那里，缺少节点行就是信号：用 `node commit P.json --run RUN_DIR
  --no-mark` 记下这次运行。

一项研究（`sweep`、`sensitivity`、`tolerance`、`zoom`、`optimize`、`study run`）完成时记为一个节点，所属需求按
同样的两条规则确定。节点保存研究的 Project，加上以角色 `study.result` 归档的研究结果摘要，来源记录为
`"kind": "study"`：

| 研究 | 节点的 Project | 归档的摘要 |
| --- | --- | --- |
| `sweep`、`sensitivity`、`tolerance`、`study run` | 研究所分析的基础 Project | `STUDY_DIR/summary.json` |
| `zoom` | 它写出的 Project，`OUT/project.json` | `OUT/trajectory.json` |
| `optimize` | 最佳 Project，`OUT/best-project.json`（没有可行设计时为基础 Project） | `OUT/result.json` |

命令在 stdout 上的 JSON 文档多出 `node`，含节点行的五个成员。研究的节点本身没有指标，因为它背后没有单独的一次
运行。样本从不成为节点，它们的记录就是研究的文件夹。超过 2 MiB 的摘要归档时去掉其中的长列表（`lists_left_out`
给出它们的长度）。只做了规划、被取消或被中断的研究不记录任何东西，Project 不是文件的研究也不记录。`sweep`、
`sensitivity` 或 `tolerance` 研究（包括由 `study run` 执行的）按其 `study.json` 写明的路径（`base_project.file`，
规划时给出的原样）寻找基础 Project：先从当前文件夹按原样找，再到研究旁边找，再到研究文件夹之上最多 8 层的每个
文件夹里找，取第一个确实保存着研究所分析的那份 Project 的文件（按摘要判断）。基础 Project 在研究期间被改过的研究
不记录，并用 `NODE_NOT_RECORDED` 警告说明（`reason` 为 `BASE_PROJECT_CHANGED`）；哪里都找不到基础 Project 的研究
以 `reason` 为 `BASE_PROJECT_NOT_FOUND` 警告，并给出记录它的 `node commit ... --artifact study.result=<summary>
--no-mark`：无论在哪里执行，它都记录到研究所属的需求上（在宿主之外，它会写明研究的 `--workspace`、`--requirement`，有方案时还有
`--branch`）。提交失败时在 stderr 上打印 `NODE_NOT_RECORDED` 警告，研究的结果和退出码保持不变。
`optimize --commit-best` 特意提交最佳 Project 的运行；这个节点就是研究的节点，不会再多一个。

如果有人特意提交一个运行已经记录过的状态，并且那个节点仍是该方案最新的节点，这次提交会接管那个节点，而不是把
同一个状态记两遍：它返回那个节点并带 `"adopted": true`，提交说明保留在该节点的里程碑标记上。如果它之后已经有了
别的节点，提交会在它们之上记一个新节点。特意提交的节点不会被接管。

## 需求的状态：`node status`

`node status [--solution NAME]` 打印一份文档，无论树有多大，它的大小都有上限。参与者读它就够了，不必逐条翻日志。

```json
{"status": "COMPLETED",
 "requirement": {"id": "d-66dcbdce1ad4", "name": "780 nm 2x beam expander", "statement": "...",
                 "created_at": "...", "updated_at": "..."},
 "solutions": [
  {"name": "s1", "title": null, "status": "abandoned", "reason": "length floor reached", "from": null,
   "head": "5a1e...", "nodes": 1, "registered": true, "milestone_count": 1,
   "milestones": [{"node_id": "5a1e...", "label": "s1·1", "message": "baseline", "t": "...",
                   "marks": ["milestone"]}],
   "last": {"node_id": "5a1e...", "label": "s1·1", "t": "...", "message": "baseline"},
   "metrics": {"node_id": "5a1e...", "label": "s1·1", "scanned": 1, "items": [
     {"id": "expanded_waist", "metric": "waist_radius_x_mm", "unit": "mm", "value": 1.996, "value_kind": "EXACT",
      "status": "PASS", "better": "margin", "margin": 0.0199,
      "best": {"node_id": "5a1e...", "label": "s1·1", "value": 1.996, "margin": 0.0199}}]},
   "conversations": [], "running": []},
  {"name": "asphere", "title": "Custom asphere", "status": "chosen", "reason": null,
   "from": {"node": "5a1e...", "solution": "s1"}, "head": "ed59...", "nodes": 1, "...": "..."}],
 "chosen": "asphere", "current": "asphere", "unassigned": {"nodes": 0},
 "counts": {"nodes": 2, "solutions": 2, "milestones": 2}, "truncated": false, "workspace": "..."}
```

- 整个工作区共用的那棵树没有需求，`requirement` 为 null。`current` 是不带 `--branch` 的提交会写入的方案。
- 每个方案给出：从哪里开始（`from`）、最新的节点（`head`、`last`）、节点数 `nodes`、准确的里程碑数
  `milestone_count`，以及最新的 20 个里程碑 `milestones`（带交付标记的节点也在内）。最多列出 200 个方案；有内容
  被省略时 `truncated` 为 true。
- `running` 列出该方案还没跑完的运行，从新到旧，最多 20 个：`{"case", "attempt", "started_at"}`，已知时另有
  `conversation` 和 `activity`（分析命令的名称）。已经结束或进程已不在的运行不会列出。
- `metrics.items` 给出每个目标在该方案最新的、带指标的节点上的取值。`best` 指出取值最好的节点，只有在存储的指标
  写明了哪个方向更好（`better`：`lower`、`higher`）或带有通过裕量（`margin`）时才给出。不会猜测方向。这份文档
  为读取指标而读的节点数有上限，最近活动的方案优先；轮到时已没有读取额度的方案带 `"metrics_skipped": true`：
  `node status --solution NAME` 给出它的指标。
- 方案的线是它分支所指的节点及其祖先。最早在该方案上提交、但已不在这条线上的节点（分支被 `node ref` 或
  `node commit --parent` 退回到它之前），仍计入 `nodes`，并以 `"off_line": true` 列在里程碑中，但它从不是 `last`，
  它的指标也不算该方案的；这时方案条目带 `"off_line": N`，即这类节点的个数。分支指向另一个方案的节点、而自己的
  线上没有自己节点的方案（`node ref` 之后，或者第一次提交的状态另一个方案已经记录过），以那个节点为 `last`，并带
  `"shared_with": <那个方案>`。
- `unassigned` 是不属于任何方案的节点数，例如被拒绝的提交留下的节点。

## 核对与复现

`node verify` 用记录自身来核对记录，不做任何改动（`--repair` 除外，见下文）：

```bash
os-optics-kit node verify
os-optics-kit node verify asphere~1 --no-engine
os-optics-kit node verify --solution asphere
```

不带参数时核对整棵树：每个存储的节点（它的 Project、每个附件和资源文件是否与哈希一致，指标是否与归档证据对应，
每个父节点是否都在）、每个分支和 `HEAD`、每份方案记录（是否有效，它开始的那个节点是否还在），以及每个标记（指向的
节点是否存在，指向的方案是否存在）。`REF` 只核对一个节点，`--solution NAME` 只核对一个方案。`--no-engine` 不再用
引擎重新读取每个 Project；`--all-nodes` 列出核对过的每个节点，而不只是有问题的。

```json
{"status": "COMPLETED", "ok": true, "scope": "tree", "checked": 12, "failed": 0, "failures": {}, "nodes": [],
 "nodes_truncated": false, "refs": {"ok": true, "problems": []}, "solutions": {"ok": true, "problems": []},
 "marks": {"ok": true, "problems": []}, "requirement": "d-66dcbdce1ad4", "workspace": "..."}
```

`verify` 只报告发现的问题，不会拒绝执行：有问题时 `ok` 为 false，退出码为 1。它的输出大小有上限：`nodes` 只列出
没有通过的节点，最多 50 个（更多时 `nodes_truncated` 为 true；`--all-nodes` 列出核对过的每个节点）。`checked` 和
`failed` 始终是准确的，`failures` 按每个失败节点最先没通过的那项检查计数（`{"TREE_OBJECT_MISSING": 1200}`），所以
每个节点都有的问题只占一行。`refs`、`solutions` 和 `marks` 里的问题各带一个 `code`：

| 代码 | 位置 | 含义 |
| --- | --- | --- |
| `TREE_OBJECT_MISSING` | `refs` | 分支或 `HEAD` 指向一个没有存储的节点 |
| `TREE_OBJECT_CORRUPT` | `refs` | 分支文件或 `HEAD` 无法读取；`message` 写明 `--repair` 命令 |
| `HEAD_DANGLING` | `refs` | `HEAD` 指向一个还没有节点的方案，下一次提交会把它理顺 |
| `HEAD_MISSING` | `refs` | 树有分支却没有 `HEAD`，下一次提交会写入它 |
| `SOLUTION_BRANCH_MISSING` | `refs` | 方案有存储的节点，分支文件却没了；`message` 写明把它恢复到最新节点的 `node ref NAME NODE`（恢复之前，向它的提交以同一个代码被拒绝） |
| `SOLUTION_RECORD_INVALID` | `solutions` | 方案记录无法读取；方案仍可从它的提交中读出 |
| `SOLUTION_FROM_MISSING` | `solutions` | 方案记录所指的起始节点没有存储 |
| `MARK_NODE_MISSING`、`MARK_SOLUTION_MISSING` | `marks` | 标记指向树里没有的节点或方案 |

`refs` 和 `solutions` 还可能带 `notes`：值得知道但不算损坏的事实，不影响 `ok`。`HEAD_UNBORN`：`HEAD` 指向早先套件
建树时写下、却从没有人提交过的 `main`。`SOLUTION_FROM_MISMATCH`：方案记录写的起始节点与它第一个节点的父节点不同
（第一次提交给了另一个 `--parent`）；`node status` 和查看器以节点为准。

### 断电后的修复

`VERSION` 和 `refs/` 下的文件与节点一样，写入时会落盘。如果磁盘没有真正落盘，断电后其中某个文件仍可能变空，或全是
NUL 字节。此时每条命令都以 `TREE_OBJECT_CORRUPT` 拒绝，消息会写明该用的命令：

```bash
os-optics-kit node verify --repair
```

只有记录表明内容唯一确定时，它才重写损坏的文件，并把损坏的文件以 `<name>~damaged` 保留在旁边，然后核对整棵树。结果中的
`repair` 包含：

- `restored`：重写的文件（`path`、`value`、`kept`）。`VERSION` 只有一种可能的内容；分支恢复到它最后一个事件所指的节点。
- `undecided`：记录无法确定的部分。对于分支，`message` 说明原因，`candidates` 列出可能的节点，文件保持原样。用
  `node show` 比较这些节点，再用消息给出的 `node ref NAME NODE` 选定。出现这种情况的原因是：某次改动被中断（分支可能
  指向改动之前或之后的节点）、有一个没有事件提到的节点可能更新，或者事件日志本身已损坏。无法确定的 `HEAD` 会移到一旁：
  树此时没有 `HEAD`，下一次指明方案的提交会写入它。

写明其他模式版本的 `VERSION` 永远不会被替换。任何节点、附件和已记录的事件都不会改动。被中断的改动所涉及的分支损坏时，
写入命令会被拒绝，以保留证据。事件日志的最后一行被截断时，`refs/` 下任何损坏的文件也同样如此。如果同时有多个分支
无法确定，请先逐一选定，再重新运行修复。

`node reproduce REF [--keep DIR]` 回答的是另一个问题：这份设计现在算出来还是记录里的数吗？

```bash
os-optics-kit node reproduce asphere
os-optics-kit node reproduce 3f9a2c --keep check-3f9a2c
```

它把节点检出到一个私有文件夹，用引擎运行，再把新运行的目标指标与记录的指标比较。它不向树写入任何东西。
`--keep DIR`（新的或空的文件夹）把检出的 Project 保留为 `DIR/project.json`，把新的运行保留为 `DIR/run`。

```json
{"status": "REPRODUCED", "node_id": "062e...", "label": "s1·2", "reason": null, "compared": 1, "different": 0,
 "items": [{"id": "spot_radius", "metric": "beam_radius_mm", "unit": "mm", "recorded": 0.0196306, "got": 0.0196306,
            "difference": 0.0, "relative_difference": 0.0, "value_kind": "EXACT", "status": "PASS",
            "got_status": "PASS", "rule": "exact", "same": true}],
 "engine": {"build_id": "...", "recorded_build_id": "..."},
 "tolerance": {"relative": 1e-09, "absolute": 1e-12, "applies_to": "..."},
 "run": {"exit_code": 0, "result_hash": "...", "recorded_result_hash": "..."}, "kept": null,
 "requirement": "d-66dcbdce1ad4", "workspace": "..."}
```

| `status` | 退出码 | 含义 |
| --- | --- | --- |
| `REPRODUCED` | 0 | 比较过的每个指标都相同 |
| `DIFFERENT` | 1 | 至少有一个指标不同（`different` 给出个数，这些项的 `same` 为 false），或者这一次引擎没有跑完这份设计（`run.exit_code`、`run.stderr`） |
| `NOT_COMPARABLE` | 0 | 没有可比较的东西；`reason` 说明原因和下一步 |

每一项给出记录的值（`recorded`）、新的值（`got`）、两者的 `difference` 和 `relative_difference`，以及所用的规则
`rule`。引擎标为 `EXACT`、且由同一个引擎构建记录的值必须完全相等；其余的值在结果给出的 `tolerance` 内比较（相对
1e-9，绝对 1e-12）。`NOT_COMPARABLE` 不是失败，原因可能是：节点没有记录指标（不带运行提交的节点，研究的节点），
指标由另一个引擎构建记录，这份设计的引擎输入已经不同（例如换了目录版本），节点无法检出，或者它的指标都不是设计的
目标。

## 指标与来源

`--run RUN_DIR` 从同一 Project 的已保存运行中取指标。套件只读取一次运行文件（`manifest.json`、其中列出的文件和
`run_stopped.json`），再请引擎判断这些字节对本次提交载入的 Project 是否仍是当前的（`os-optics results
freshness`，并按清单校验文件）；指标、来源块和归档证据都取自同一批字节。其他 Project 的运行、文件已改动的运行，
或读取期间被替换的运行（文件与已读的清单不符），以 `METRICS_STALE` 拒绝（详情 `freshness`、`reasons`、运行的和
Project 的哈希）；提交不会再次读取 Project 文件，因此提交期间替换该文件也无法挂上另一个设计的运行。带配置的
Project 的运行以 `RUN_NOT_READABLE` 拒绝。运行中的每个目标成为一个指标项：
`id`、`metric`、`value`、`unit`、`bounds`、`value_kind`（`EXACT`、`BOUNDED` ……）、`value_basis`、`status` 和
`assessment`（`MET`、`UNMET`、`INDETERMINATE`、`NOT_APPLICABLE`），与运行所述一致。运行的 `manifest.json`、
`local_validation.json` 和 `simulation_result.json` 作为附件归档（角色 `run.manifest`、`run.record`、
`run.result`）；它们的 SHA-256 摘要就是来源块中的 `evidence`：归档字节的哈希，`verify` 会重新计算。来源块还写明
运行的身份：`source: "run"`、Project 哈希（osc1）、引擎输入和结果哈希、引擎构建和版本、目录版本以及
`freshness: "CURRENT"`；`verify` 用归档的记录核对这些值。

`--metrics M.json` 从你写的文件中取指标，用于其他评估器或测量得到的值：

```json
{"project_hash": "<osc1 hash of the committed Project>",
 "engine_build_id": "...", "catalog_version": null,
 "metrics": [{"id": "spot_radius", "metric": "beam_radius_mm", "value": 0.0197, "unit": "mm",
              "bounds": {"maximum": 0.03}, "value_kind": "EXACT", "assessment": "MET"}]}
```

`metrics` 是指标项列表，或以 `id` 为键的对象。缺少 `project_hash` 的文件被拒绝（`METRICS_INVALID`）；给出另一个
Project 的哈希时为 `METRICS_STALE`（原因 `PROJECT_CHANGED`）。单位、边界、`value_kind` 和 `value_basis` 原样保留（`bounds` 是对象或 null）；
该文件以角色 `metrics` 归档。`--run` 与 `--metrics` 互斥；两者都不给的提交记录 `metrics: null`。

只有当两个节点用同一个引擎构建、同一个目录评估时，`diff` 才把指标标为 `comparable`（运行取其自身的
`catalog_version`，无目录的运行为 null；不含 `engine_build_id` 或 `catalog_version` 的指标文件视为用提交节点的
引擎和目录计算）；否则 `reasons` 列出
`ENGINE_BUILD_DIFFERS`、`CATALOG_DIFFERS` 或 `NO_METRICS`。对每一项，只有在指标可比较、两个值都是 `EXACT` 且单位
相同时才给出 `delta`（`b - a`）。

## 附件

`--artifact ROLE=FILE` 归档任意文件（可重复）。角色须匹配 `[a-z][a-z0-9_.-]{0,63}`（否则为
`ARTIFACT_ROLE_INVALID`）；文件不存在时以 `INPUT_NOT_FOUND` 拒绝。字节只存一份，位于
`artifacts/<前两位十六进制>/<sha256>.<ext>`（`ext` 取自文件后缀，否则为 `bin`），节点列出
`{role, sha256, size, ext, name}`。角色是开放的元数据：读取方保留它不认识的角色。套件自己使用 `run.manifest`、
`run.record`、`run.result`、`metrics`、`resource` 和 `study.result`（完成的研究的结果摘要）。

查看器还读取另外两个角色 `viewer_scene_json` 与 `viewer_snapshot_json`（均可为 `.gz` 文件），作为节点归档的查看器证据：
`os-optics-kit view --tree` 在两个页面中展示设计树，并在 `/audit?node=<id>` 展示单个节点（见[查看器指南](viewer.md#设计树--tree)）。

### 处方谱系

`os-optics-kit node commit P.json --prescription original.dat --architecture doublet` 将原方字节作为附件归档，
并把原方的 SHA-256 绑定到该节点。每个明确声明的物理母方使用一次 `--physical-parent SHA256`。
`--parent REF` 仍表示 Project 的编辑父节点。共用 Project、架构标签相同或沿用某种方法都不会自动产生物理亲缘。
可用 `--artifact note=notes.md` 一并保存声明依据。

`os-optics-kit node lineage` 核对全部已存节点的归档字节。`files` 统计节点对原文件的引用次数，
`unique_prescriptions` 统计不同字节摘要的数量，`architecture_labels` 只列显式标签。
`unclassified` 和 `conflicting_labels` 分别列出待分类和标签冲突的摘要。找不到原方字节的母方标为 `missing`。
`indexed` 只说明已收录对应字节。用 `node verify` 核对 Project 的编辑父节点和全部附件。
`node diff A B` 分别给出 `prescriptions.same_bytes` 和 `same_project`，只有一方提供原文件时前者为 null。

迁移本地记录前，可从 `os_optics_kit` 导入 `tree` 并调用 `tree.audit_prescriptions(records)`。
每个原文件给一条字典，含 `path`、可选的预期 `sha256`、可选的 `architecture`，以及用 `parents` 表示的母方摘要列表。
该只读清点按不同路径统计文件，核对提供的摘要，忽略旧评分等无关字段。只映射有据可查的物理亲缘。
将选定原方和对应的原生 Project 一同提交，用[团队账本](design-team.md)记录可复用方法。

## 相对资源文件

Project 可以引用其旁边的文件：LCOS 或 DMD 图案 `{"kind": "FILE", "file_name": "slm.npy", "sha256": ...}`
（`os-optics-kit modulator place` 和 `set-pattern` 会写出这样的图案）。引擎从 Project 文件所在目录读取它，设计树
使用同一个基准目录：

- `commit` 从 Project 文件所在目录读取每个 `file_name`，按 Project 校验其 SHA-256，归档它（角色 `resource`），
  并列入 `identity.resources`（`path`、`sha256`、`size`、`kind`、`pointer`）。
- `checkout` 把每个资源文件按其 `path` 写入 `--out` 所在目录，规则与 Project 相同（已存在的不同文件需要
  `--overwrite`），因此检出的 Project 可以原样运行。

拒绝情形：提交时文件不在 Project 旁边（详情 `path`、`pointer`、`base`），或检出时其归档副本已不存在（`path`、
`sha256`），为 `RESOURCE_MISSING`；文件不是 Project 所绑定的那个，为 `RESOURCE_HASH_MISMATCH`；`file_name` 不是
单纯的文件名（含目录部分、`..` 或绝对路径），以及 Project 中其他指向文件的成员（`file`、`path`、`uri`、`url`、
`*_file`、`*_path` ……），为 `RESOURCE_UNSUPPORTED`，这样树无法携带的引用绝不会被悄悄丢掉。

## 事件、恢复与并发写入

`events.jsonl` 记录每一次引用变更，每行一个 JSON 对象：
`{"schema": "os-optics-kit.tree.event", "v": 1, "seq": 7, "t": "2026-12-11T12:00:00Z", "type": "commit", ...}`。
类型：`commit`（`branch`、`old`、`new`、`node_id`、`parents`、`project_hash`、`summary`、`changes`）、`ref`
（`branch`、`old`、`new`、`node_id`）、`head`（`old`、`new`、`node_id`）和 `gc`（`removed`、`grace_s`）。`seq` 在
整个工作区内连续无间隙。读取方按 `seq` 排序，跳过不认识的类型，并暂缓未写完的最后一行（尚无换行），直到它完整或
被恢复。

一次提交先在不持锁的情况下发布：资源文件、证据和附件、对象，然后是节点，每个都先写到 `tmp/`、刷新到磁盘，再以不
覆盖的方式移入目标位置（已存在的有效文件直接复用）。随后在短暂持有的工作区锁下执行一次引用事务：

1. 分配 `seq` = 最后一个序号 + 1；
2. 写入意图记录 `tmp/intent.json`（`seq`、引用、其旧值和新值、完整事件）；
3. 替换引用文件：**正是这次写入使提交可见**；
4. 追加事件行并刷新到磁盘；
5. 删除意图记录。

每次获取锁时先做恢复：被截断的事件行（没有末尾换行）会被截掉；遗留的意图记录在引用已是新值时前滚（补写其事件），
在引用仍是旧值时回滚（不写事件；该序号保持空闲），其他情况直接丢弃。因此被中断的提交要么连同其事件一起可见，要么
不存在；它已发布的文件不可达，直到 `gc` 删除它们。引用、`HEAD` 和意图记录都先写到临时文件、刷新，再改名覆盖旧文件。

追加一行会使 `events.jsonl` 超过 8 MiB 之前，该文件被改名为 `events/<first seq>.jsonl`（20 位数字），并开始新的
`events.jsonl`；其第一个事件的 `seq` 等于被轮转段的最后一个 `seq` + 1。若在改名和追加之间崩溃，就没有
`events.jsonl`，下一个序号从最新的段读取，因此序号仍连续无间隙。（`OS_OPTICS_KIT_TREE_ROTATE_BYTES` 可为测试调小
该大小。）

锁是 `.os-optics/lock` 上的字节锁，只在恢复、比较并交换检查、闭包检查和引用事务期间持有。写入方最多等待 30 秒，
之后以 `TREE_LOCK_BUSY` 拒绝。不支持字节锁的文件系统（某些网络共享）以 `TREE_LOCK_UNAVAILABLE` 拒绝：请把工作区
放在本地磁盘上。不能写工作区的进程（宿主的只读沙箱、只读文件夹或文件）无论要写什么，都立即以 `WRITE_DENIED` 拒绝。
读取不取锁、不写任何东西，所以 `requirement list`、`node status`、`log`、`show`、`diff`、`solution list` 和
`verify` 在那里照常回答；`gc --dry-run` 则不取锁报告，给出 `"read_only": true`，中断的写入方留下的事交给下一个
写入方完成。

`gc` 删除任何分支和 `HEAD` 都不可达的节点、对象和附件，以及 `tmp/` 中的遗留文件，前提是它们比宽限期更旧
（`--grace`，默认 `1h`；也可写 `90s`、`30m`、`2d` 或秒数）。`--dry-run` 列出可删除的内容而不删除。回收与写入方
并存时是安全的：写入方在取锁之前发布，因此其新文件较新、受宽限期保护；复用已存在的文件会刷新其时间；提交在锁下
再次检查其节点、对象和附件都在，并重新发布被回收删掉的部分。即使 `--grace 0` 也绝不会让引用指向缺失的文件。`gc` 从不触碰 `solutions/`、`marks.jsonl` 和
`provenance.jsonl`；不论引用怎样，它都保留（连同其祖先）方案记录所指的起始节点和每个里程碑：带标记的节点，以及
有人特意提交、里程碑又没有撤回的节点。所以方案被退回到它之前的里程碑仍会保留；`node unmark REF milestone` 解除
这种保留。结果在 `pinned` 下给出它们的个数。

## 拒绝代码

| 代码 | 情形 |
| --- | --- |
| `TREE_NOT_FOUND` | 工作区里还没有任何记录（`commit` 和 `solution start` 会开始记录），或者工作区有需求但没有当前需求（`requirements` 列出它们：`os-optics-kit requirement use ID`） |
| `REQUIREMENT_NOT_FOUND` | `--requirement` 指向的需求不在工作区里（`requirements` 列出已有的需求） |
| `REQUIREMENT_HOST_OWNED` | 在宿主内，`--requirement` 指向绑定需求之外的需求：去掉它，或用宿主的 `requirement` 工具切换（操作 `continue`、`new`） |
| `SOLUTION_NOT_FOUND` | `solution status`、`solution title`、`status --solution` 或 `verify --solution` 指向的方案不存在（`solutions` 列出已有的方案） |
| `SOLUTION_REQUIRED` | 树里有多个方案且没有当前方案时，执行不带 `--branch` 的 `commit` |
| `SOLUTION_NAME_TAKEN` | 新方案的名字及其全部带后缀的名字都已被占用 |
| `VARIANT_BASELINE_PROTECTED` | 在宿主内，提交或引用更新要移动的不是进程所绑定的那个方案（"you are bound to solution X of requirement Y; B is another solution: commit without --branch, or change solution with the host's `requirement` tool (action solution)"）；或者，绑定到需求而没有自己方案的进程（早先的宿主）要接着写宿主绑定给另一个对话的方案：消息写明每次提交都要给的 `node commit FILE --branch NAME`，或宿主的 `requirement` 工具 |
| `SOLUTION_BRANCH_MISSING` | 向一个存储了节点、分支文件却已丢失的方案提交：用消息写明的 `node ref NAME NODE` 恢复它 |
| `TREE_VERSION_UNSUPPORTED` | `VERSION` 给出的是另一个模式版本（`found`、`supported`） |
| `TREE_OBJECT_CORRUPT` | 存储的对象、节点、附件、引用、事件或 `VERSION` 校验失败（`kind`、`path`、`expected`、`actual`）；对于引用或 `VERSION`，消息写明用于恢复的 `node verify --repair` |
| `TREE_OBJECT_MISSING` | 节点引用的文件已不存在（`kind`、`path`） |
| `TREE_LOCK_BUSY` | 另一个写入方持锁达 30 秒 |
| `TREE_LOCK_UNAVAILABLE` | 文件系统不提供字节锁 |
| `READ_DENIED` | 本进程不能读取输入文件或工作区；消息会指出哪个文件或文件夹不可读 |
| `WRITE_DENIED` | 本进程不能写工作区或命令要写的文件（只读沙箱、只读文件夹或文件）；消息保留系统原话（"Permission denied"、"Read-only file system"）；读取照常 |
| `REF_CHANGED` | 比较并交换发现了另一个头节点（`branch`、`expected`、`actual`） |
| `REF_NOT_FOUND`、`REF_AMBIGUOUS` | 引用不指向任何节点（"'X' is no solution, node id or unique node-id prefix (6 or more hex characters); a label such as s1·3 is not a reference: give the node_id that 'node log SOLUTION' lists beside it (SOLUTION~N counts back from the solution's newest node)"），或指向多个节点（`candidates`） |
| `NODE_NOT_FOUND` | 某个节点 ID（引用或父节点）不在树中，例如其间已被 `gc` 删除 |
| `HEAD_DETACHED` | `HEAD` 是节点 ID 时执行不带 `--branch` 的 `commit`：请给出 `--branch` |
| `BRANCH_NAME_INVALID` | 方案名违反上述规则 |
| `METRICS_STALE` | 运行或指标文件不属于所提交的 Project |
| `METRICS_INVALID`、`RUN_NOT_READABLE` | 指标文件或运行目录无法读取 |
| `RESOURCE_MISSING`、`RESOURCE_HASH_MISMATCH`、`RESOURCE_UNSUPPORTED` | 见“相对资源文件” |
| `ARTIFACT_ROLE_INVALID`、`INPUT_NOT_FOUND` | 角色无效，文件不存在 |
| `ARGUMENTS_INVALID` | `--run` 与 `--metrics` 同时给出、`abandoned` 没有 `--reason`、`--no-mark` 与 `--mark milestone` 同时给出、`checkout --out` 与资源文件同名，或其他无效组合 |
| `OUTPUT_EXISTS` | `checkout --out`（或其旁边的资源文件）已存在且字节不同 |

无效的 Project 以引擎自己的代码拒绝（`PROJECT_INVALID` ……）。`os-optics-kit requirement` 另有两个代码：在宿主内
执行 `new`、`use`、`set` 时的 `REQUIREMENT_HOST_OWNED`（这些由宿主的 `requirement` 工具来做：`new`、`continue`、
`rename`），以及 `REQUIREMENT_NOT_FOUND`。

## Python API

CLI 调用的是同一组函数：

```python
from os_optics_kit import tree

base = tree.commit("baseline.json", message="baseline", run="run-baseline", workspace=".")
started = tree.solution_start("cand-a", start=base["node_id"], title="Biconvex L1", workspace=".")
cand = tree.commit("cand-a.json", branch=started["solution"], run="run-a", workspace=".")
print(tree.resolve("cand-a~1", workspace=".") == base["node_id"])
print(tree.diff(base["solution"], "cand-a", metrics_only=True, workspace=".")["metrics"]["comparable"])
print([s["name"] for s in tree.status(workspace=".")["solutions"]])
tree.checkout("cand-a", "picked/project.json", workspace=".")
for event in tree.read_events(workspace=".", after_seq=0):
    print(event["seq"], event["type"])
```

`tree` 导出 `commit`、`checkout`、`diff`、`log`、`show`、`resolve`、`set_ref`、`gc`、`layout`、`verify`、
`status`、`mark`、`solution_start`、`solution_list`、`solution_status`、`solution_title`、`read_events`、`schema`、
`open_tree`、`open_store` 和 `TreeStore`，以及常量 `STORE_DIR`（`.os-optics`）、`SCHEMA_VERSION` 和
`ROTATE_BYTES`。`node reproduce` 对应 `os_optics_kit.tree.api.reproduce(ref, keep=None)`。每个函数都接受
`workspace=` 和 `requirement=`（需求的标识；`None` 指整个工作区共用的那棵树；不给则用绑定的或当前的需求）。
它们以 `os_optics_kit.workflow_common.WorkflowError` 抛出上述代码（`.code`、`.details`）。

## 模式与共享样例

`os-optics-kit node schema tree|node|event|artifact` 打印 `VERSION`、节点、事件和附件引用的 JSON Schema（draft
2020-12）。仓库在 [docs/design-tree](../design-tree/README.md) 下发布这些模式，以及一棵由 CLI 生成、含三个分支和
20 个节点的树，供不导入套件而读取设计树的程序使用（说明为英文）。
