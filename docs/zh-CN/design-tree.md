# 设计树

[os-optics-kit](../../README.zh-CN.md) · [English](../en/design-tree.md) · 简体中文

`os-optics-kit node` 把设计里程碑记录在工作区内的一棵树中，位于 `.os-optics/` 下。一个节点（node）保存一个
Project、它的父节点、相对第一个父节点改了什么、该 Project 一次运行的指标及其来源（provenance）、评估所用的引擎和
目录，以及归档的文件（例如运行证据）。分支为各条工作线命名（`main`、`cand-a` ……）。每条命令都是一个只读写文件的
进程：编码 Agent、脚本或人都可以记录基线、分出候选、比较它们，之后再从新的进程检出其中一个，无需运行查看器或服务。

## 安装与入口

`python -m pip install os-optics-kit` 安装此命令。`commit` 和 `checkout` 用引擎 `os-optics`（随套件安装）加载
Project 并计算其哈希；`node --help` 以及每个子命令的 `--help` 不会导入引擎。

```text
os-optics-kit node commit P.json [--branch BRANCH] [--parent REF|HEAD|none]... [-m MSG]
    [--metrics M.json | --run RUN_DIR] [--artifact ROLE=FILE]... [--expect-head ID] [--workspace DIR]
os-optics-kit node log [REF] [--all] [--graph] [--workspace DIR]
os-optics-kit node show REF [--project] [--workspace DIR]
os-optics-kit node diff A B [--metrics-only] [--workspace DIR]
os-optics-kit node checkout REF --out P.json [--overwrite] [--workspace DIR]
os-optics-kit node ref BRANCH NODE [--expect OLD] [--workspace DIR]
os-optics-kit node gc [--dry-run] [--grace 1h] [--workspace DIR]
os-optics-kit node schema tree|node|event|artifact [--workspace DIR]
```

工作区是包含 `.os-optics/` 的目录。`--workspace DIR` 指定它；不指定时，取当前目录及其各级父目录中最近的一个含有
`.os-optics/VERSION` 的目录，都没有则取当前目录。只有 `commit` 会创建缺失的树；除 `schema` 外，其他命令都以
`TREE_NOT_FOUND` 拒绝。

每条命令在 stdout 打印一个紧凑 JSON 文档（`"status": "COMPLETED"`）并以 0 退出；拒绝时在 stderr 打印
`{"error": {"code", "message", ...}}` 并以 4 退出。`node show --project` 打印 Project 本身，`node schema X` 打印
JSON Schema。

## 目录布局

```text
.os-optics/
  VERSION                         {"schema":"os-optics-kit.tree","schema_version":1}
  lock                            工作区字节锁文件（内容无关紧要）
  objects/ab/<project_hash>.json  规范化的 Project 字节；ab = 前两位十六进制数字
  nodes/<node_id>.json            不可变的节点文档
  refs/heads/<branch>             节点 ID 加换行
  refs/HEAD                       "ref: refs/heads/<branch>"（符号引用）或一个节点 ID（分离状态）
  artifacts/cd/<sha256>.<ext>     归档的字节（运行证据、资源文件、你自己的文件）
  events.jsonl                    当前事件段
  events/<first_seq>.jsonl        轮转出去的事件段（20 位的首个序号）
  tmp/                            同一卷上的暂存区；tmp/intent.json 是未完成的引用更新
```

对象、节点和附件都不可变，并以内容命名：对象以 Project 的引擎哈希（`osc1`，`ProjectDocumentV2.content_hash()`）
命名，附件以其字节的 SHA-256 命名，节点以其 `identity` 块的 SHA-256 命名。对象就是运行写成 `RUN/project.json` 的
规范形式（键排序、缩进、末尾换行）。每次读取都会校验读到的内容；字节与名称不再相符的文件以
`TREE_OBJECT_CORRUPT` 拒绝，节点引用但已不存在的文件以 `TREE_OBJECT_MISSING` 拒绝。

节点（`os-optics-kit.tree.node`，版本 1）的成员为 `schema`、`schema_version`、`node_id`、`identity` 和
`recorded`。`identity` 包含 `parents`、`project`（`hash`、`sha256`、`size`）、`edit`（`message`、`base`，以及
`changes`：每个改动字段一个 RFC 6901 `pointer` 和可读的 `path`）、`metrics`、`engine`（`version`、`build_id`）、
`catalog`（`pinned_version`、`active_version`、`active_sha256`）、`artifacts` 和 `resources`。`recorded`（时间、
主机、进程、套件版本）不在参与哈希的 identity 中，因此同一次提交做两次，只要引擎构建和目录相同，无论在哪台机器上，得到的 `node_id` 都相同。

分支名只用小写字母，这样两个名字在不区分大小写的磁盘上也不会冲突：`[a-z0-9][a-z0-9._-]*`，最多 63 个字符，不含
`..`，不以 `.`、`.lock` 或 `.tmp` 结尾，不是 Windows 设备名（`con`、`nul`、`com1` ……），不是 `head`，也不是 64 位
十六进制数字。其他名字以 `BRANCH_NAME_INVALID` 拒绝。

## 完整示例：一条基线和两个并列候选

记录一条基线，附上其运行的指标和一份说明：

```bash
os-optics project run baseline.json --out-dir run-baseline
os-optics-kit node commit baseline.json --branch main -m "baseline" --run run-baseline --artifact note=notes.md
```

```json
{"status": "COMPLETED", "node_id": "5f0c...", "created": true, "ref_updated": true, "branch": "main",
 "old": null, "parents": [], "project_hash": "8a41...", "changes": 0, "metrics": 3, "artifacts": 4,
 "resources": 0, "seq": 1, "workspace": "..."}
```

第一次提交会创建这棵树。`refs/HEAD` 初始为 `ref: refs/heads/main`。不给 `--parent` 时，提交的父节点是其分支的
头节点（新分支则取 `HEAD` 解析到的节点）；`--parent none` 产生一个根节点。

在副本中修改一个半径，运行并提交到 `main`；再从该节点分出两个候选：

```bash
os-optics project run radius.json --out-dir run-radius
os-optics-kit node commit radius.json --branch main -m "L1 S1 radius 51.5 mm" --run run-radius
os-optics project run cand-a.json --out-dir run-a
os-optics-kit node commit cand-a.json --branch cand-a --parent main -m "biconvex L1" --run run-a
os-optics project run cand-b.json --out-dir run-b
os-optics-kit node commit cand-b.json --branch cand-b --parent main -m "LCOS blaze" --run run-b
```

改一个半径就是改一个字段：第二个节点的 `changes` 恰好只有一个指针，例如
`/optical_models/0/model/surfaces/0/radius_mm`。用相同的 Project、指标、附件和说明重复一次提交，会返回同一个
`node_id`，并带 `"created": false`，不写入任何内容。它仍会获取一次工作区锁，因此若该节点的提交在写入引用之后被中断，
会先补完该事务（补写其事件，在 `recovered` 中报告），重复提交才报告成功。

查看和比较：

```bash
os-optics-kit node log --all --graph
os-optics-kit node show cand-a
os-optics-kit node diff cand-a cand-b
os-optics-kit node diff main cand-a --metrics-only
```

`log` 列出从 `REF`（默认 `HEAD`；`--all` 时从每个分支）可达的节点，子节点在父节点之前，每个节点给出 `node_id`、
`parents`、`project_hash`、`message`、`t`、`refs` 及其指标数量；`--graph` 另给出 `edges`（`[child, parent]`）、
各分支头和 `HEAD`。`show` 打印节点、指向它的引用和一个 `verification` 块：它重新计算对象、每个附件和每个资源文件
的哈希并逐项报告，因此损坏的数据块不会导致失败，而是直接可见；其中 `metrics` 项（`ok`、`problems`）不借助引擎检查
指标确属该节点：来源块指向节点的 Project，归档的运行记录写明该 Project 以及来源块中的引擎输入和结果哈希，归档的
清单按 SHA-256 列出归档的记录和结果（指标文件则须写明节点的 Project）。`diff A B` 给出 Project 的改动及其取值
（`project.changes`：`pointer`、`path`、`before`、`after`）、并排的指标，以及增加和移除的附件。

引用（`REF`、`A`、`B`、`NODE`）可以是 `HEAD`、分支名、节点 ID，或至少 6 位十六进制数字的唯一前缀
（`REF_AMBIGUOUS` 会列出候选），后面可跟 `~N` 表示沿第一父节点回退 N 步（`main~2`）。分支名优先于前缀。

从新的进程检出一个候选，再运行它：

```bash
os-optics-kit node checkout cand-a --out picked/project.json
os-optics project run picked/project.json --out-dir run-picked
```

`checkout` 校验节点、其对象（SHA-256 和引擎哈希）以及每个归档附件，把 Project 写到 `--out`，把资源文件写在它旁边，
并移动 `HEAD`：`REF` 是分支名（或 `HEAD`）时指向该分支，否则指向节点 ID（分离状态）。已存在且字节不同的 `--out`
会被拒绝（`OUTPUT_EXISTS`），除非给出 `--overwrite`；字节相同则没问题。检出从不需要原来的运行目录：证据就在树中。
其输出给出 `node_id`、`project_hash`、`out`、`resources` 以及它校验过的证据文件数。

`node ref BRANCH NODE` 创建或移动一个分支；`--expect OLD` 使其成为比较并交换（`--expect none`：该分支必须尚不
存在）。`commit --expect-head ID` 对提交所移动的分支做同样的检查。如果其间有另一个进程移动了该分支，命令以
`REF_CHANGED`（`expected`、`actual`）拒绝，且不写入任何内容；读取新的头节点后再做决定。不带 `--parent` 的提交
期望分支仍在它读取时的位置（包括尚不存在），因此两个进程向同一分支提交、或创建同一个新分支时不会相互覆盖：
其中一个得到 `REF_CHANGED`。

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
`run.record`、`run.result`、`metrics` 和 `resource`。

查看器还读取另外两个角色 `viewer_scene_json` 与 `viewer_snapshot_json`（均可为 `.gz` 文件），作为节点归档的查看器证据：
`os-optics-kit view --tree` 在两个页面中展示设计树，并在 `/audit?node=<id>` 展示单个节点（见[查看器指南](viewer.md#设计树--tree)）。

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
放在本地磁盘上。

`gc` 删除任何分支和 `HEAD` 都不可达的节点、对象和附件，以及 `tmp/` 中的遗留文件，前提是它们比宽限期更旧
（`--grace`，默认 `1h`；也可写 `90s`、`30m`、`2d` 或秒数）。`--dry-run` 列出可删除的内容而不删除。回收与写入方
并存时是安全的：写入方在取锁之前发布，因此其新文件较新、受宽限期保护；复用已存在的文件会刷新其时间；提交在锁下
再次检查其节点、对象和附件都在，并重新发布被回收删掉的部分。即使 `--grace 0` 也绝不会让引用指向缺失的文件。

## 拒绝代码

| 代码 | 情形 |
| --- | --- |
| `TREE_NOT_FOUND` | 工作区中没有 `.os-optics/`（只有 `commit` 会创建） |
| `TREE_VERSION_UNSUPPORTED` | `VERSION` 给出的是另一个模式版本（`found`、`supported`） |
| `TREE_OBJECT_CORRUPT` | 存储的对象、节点、附件、引用、事件或 `VERSION` 校验失败（`kind`、`path`、`expected`、`actual`） |
| `TREE_OBJECT_MISSING` | 节点引用的文件已不存在（`kind`、`path`） |
| `TREE_LOCK_BUSY` | 另一个写入方持锁达 30 秒 |
| `TREE_LOCK_UNAVAILABLE` | 文件系统不提供字节锁 |
| `REF_CHANGED` | 比较并交换发现了另一个头节点（`branch`、`expected`、`actual`） |
| `REF_NOT_FOUND`、`REF_AMBIGUOUS` | 引用不指向任何节点，或指向多个节点（`candidates`） |
| `NODE_NOT_FOUND` | 某个节点 ID（引用或父节点）不在树中，例如其间已被 `gc` 删除 |
| `HEAD_DETACHED` | `HEAD` 是节点 ID 时执行不带 `--branch` 的 `commit` |
| `BRANCH_NAME_INVALID` | 分支名违反上述规则 |
| `METRICS_STALE` | 运行或指标文件不属于所提交的 Project |
| `METRICS_INVALID`、`RUN_NOT_READABLE` | 指标文件或运行目录无法读取 |
| `RESOURCE_MISSING`、`RESOURCE_HASH_MISMATCH`、`RESOURCE_UNSUPPORTED` | 见“相对资源文件” |
| `ARTIFACT_ROLE_INVALID`、`INPUT_NOT_FOUND` | 角色无效，文件不存在 |
| `ARGUMENTS_INVALID` | `--run` 与 `--metrics` 同时给出、`checkout --out` 与资源文件同名，或其他无效组合 |
| `OUTPUT_EXISTS` | `checkout --out`（或其旁边的资源文件）已存在且字节不同 |

无效的 Project 以引擎自己的代码拒绝（`PROJECT_INVALID` ……）。

## Python API

CLI 调用的是同一组函数：

```python
from os_optics_kit import tree

base = tree.commit("baseline.json", branch="main", message="baseline", run="run-baseline", workspace=".")
cand = tree.commit("cand-a.json", branch="cand-a", parents=[base["node_id"]], run="run-a", workspace=".")
print(tree.resolve("cand-a~1", workspace=".") == base["node_id"])
print(tree.diff("main", "cand-a", metrics_only=True, workspace=".")["metrics"]["comparable"])
tree.checkout("cand-a", "picked/project.json", workspace=".")
for event in tree.read_events(workspace=".", after_seq=0):
    print(event["seq"], event["type"])
```

`tree` 导出 `commit`、`checkout`、`diff`、`log`、`show`、`resolve`、`set_ref`、`gc`、`verify`、`read_events`、
`schema`、`open_store` 和 `TreeStore`，以及常量 `STORE_DIR`（`.os-optics`）、`SCHEMA_VERSION` 和
`ROTATE_BYTES`。它们以 `os_optics_kit.workflow_common.WorkflowError` 抛出上述代码（`.code`、`.details`）。

## 模式与共享样例

`os-optics-kit node schema tree|node|event|artifact` 打印 `VERSION`、节点、事件和附件引用的 JSON Schema（draft
2020-12）。仓库在 [docs/design-tree](../design-tree/README.md) 下发布这些模式，以及一棵由 CLI 生成、含三个分支和
20 个节点的树，供不导入套件而读取设计树的程序使用（说明为英文）。
