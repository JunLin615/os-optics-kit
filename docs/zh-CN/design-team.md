# 设计团队

以下介绍默认流程。做消融实验时可使用 [FAREMA 实验控制参数](farema.md)。

`os-optics-kit team` 让任何智能体都能像一个小型工程团队那样完成长期的光学设计：常驻的主导者（lead）掌握用户目标和战略，临时参谋（staff）给出独立判断，战术指挥官（tactical commander）执行授权任务，秘书（secretary）整理记录。Kit 提供共享记录、角色卡和启动简报；子智能体由宿主提供。只要智能体能运行命令行即可单独使用；OS Optics Agent 另外提供了对应的子智能体预设。

简单任务不需要这些：直接设计，并在[设计树](design-tree.md)中标记里程碑即可。团队记录所指向的需求、方案和节点，见
[工作是怎样组织的](requirements-and-solutions.md)。

## 设计模式

用户的设计模式决定智能体是否主动采用团队架构。它是所有智能体宿主共用的一项设置：

| 模式 | 智能体的做法 |
| --- | --- |
| 自主设计（Autonomous），默认 | 主导设计并自主完成。按任务决定如何组织：简单任务独自完成，长期或困难的任务以团队方式进行（记录、子智能体、独立评审）。 |
| 用户主导（User-Directed） | 按用户的指示工作，不主动建立团队记录、启动子智能体或发起评审。用户需要时，所有工具、skill 和 `team` 命令仍可使用。 |

两种模式下，用户的明确指示都优先。没有单独的“自动”模式：自主设计本身就会按任务调整组织方式。

```sh
os-optics-kit mode                      # 当前模式及其对智能体的要求
os-optics-kit mode set user-directed    # 或：autonomous、自主设计、用户主导
os-optics-kit mode clear                # 恢复默认
```

设置保存在 `~/.os-optics/settings.json`（可用 `$OS_OPTICS_USER_SETTINGS` 指定其他位置）；宿主可用
`OS_OPTICS_DESIGN_MODE` 为单次会话覆盖。智能体在每个新任务开始时运行 `os-optics-kit mode` 读取它（skill 的第一步已写明）。OS Optics Agent 在工作台顶部显示同一设置。

### 无人值守运行（自主设计）

自主设计模式下，设计运行期间不需要任何人回答问题；用户仍可随时介入，且其指示优先。智能体及其启动的每个子智能体自行处理普通的歧义（采用最合理的理解并记录为假设，必要时保留另一种理解作为备选路线），通过推理、kit 工具、实验或独立参谋评审解决不确定性，在工具、子智能体或宿主能力不可用时自行调整，并且从不请求批准方案、结果或下一步。困难、缺少非关键信息或优化未达到目标都不是停止的理由；只有在有证据表明某项明确的限制无法满足时，才判定目标不可达。只有用户本人才能授权的事项（以其账户发布、花费、设计之外的操作）不会代为决定，而是留待用户并在最终报告中写明。

`os-optics-kit mode` 会报告 `interaction`：自主设计为 `unattended`，用户主导为 `interactive`（遇到应由用户决定的选择时会询问用户）。`team brief` 和 `team review start` 生成的每份子智能体简报在两种模式下都包含“Working unattended”一节，因为子智能体没有可询问的人；在自主设计模式下，主导者的简报也包含这一节。宿主还可以在运行时强制执行：OS Optics Agent（通过 OS Optics Harness）在自主设计模式下拒绝所有智能体发起阻塞式提问。

## 记录

所有内容以只追加日志的形式保存在 `.os-optics/team/` 中，就在团队所做需求的设计树旁边：

| 部分 | 保存什么 |
| --- | --- |
| 原始需求 | 用户的原话（`team init --brief FILE`），永不改写 |
| 台账 | 用户变更与外部约束（附来源）、团队的假设、评价标准和策略（可修订，保留每个版本）、事实（附证据）、观点（解释）和方法（附适用条件、证据强度和反例）。带指标的条目注明它是最终目标、代理指标还是诊断指标。 |
| 路线 | 每条技术路线、设计意图和状态（active、paused、stopped）。每条路线在设计树里用自己的方案（默认是同名的方案），所以两条路线不会写到同一条节点线上。停止一条路线只记录"停止投入"的决定，并不证明它不可行。 |
| 任务 | 委派的工作：授权、修订、实例之间的交接说明和结果。任务的生命周期独立于执行它的实例。 |
| 评审 | 两阶段独立评审：`reviews/R1/brief-initial.md`、`initial.md`、`brief-history.md`、`final.md`。评审者把每次判断写入以评审编号命名的文件，再提交。 |
| Skills | 任务级私有 skill；项目级和用户级见下文。 |

## 角色

`os-optics-kit team role list` 与 `team role show ROLE` 打印角色卡。

- **主导者**：掌握根目标，选择路线并分配投入；用户的要求未满足时持续探索新的初始结构（自己定的标准不拖延交付）；按授权委派；随时可自行查看原始结果；发起评审并做决定。
- **光学参谋**：独立评审技术路线、设计树和背后的物理；提出新结构和实验，但不动手实现。可选方法（逐面诊断、新结构公平评价、结构变异、跨构型嫁接、参数空间映射、多样性存档）是菜单，不是清单。
- **任务参谋**：独立检查团队是否仍在解决用户真正的问题。先只依据用户原话和原始结果独立判断，再与团队的标准历史和投入分配对比。
- **战术指挥官**：使用 kit 工具自主完成一项授权任务，并留下交接说明。
- **秘书**：在主导者授权范围内整理记录、交接和实例接替；不决定战略。

## 决定并行工作量

简单任务可由主导者独立完成。启动、恢复任务和调整策略时，比较不同光学起点、结构和物理假设的独立探索价值与机会成本。例如设计扩束镜时，可让不同指挥官分别探索伽利略式和开普勒式结构，各用独立方案和记录。每条强耦合路线由该路线的指挥官连续负责处方、脚本、求解和候选历史。仅分派调研、核算和评审并未分派设计工作。

查看宿主实际可用名额、CPU、内存、负载、在运行的作业、已知模型限制和用户预算。计算繁忙时可并行准备设计，错峰求解。名额有限时优先安排信息价值高的路线，资源信息不全时按已知条件继续。有新证据、路线停滞、工作完成或资源变化时，随时增减、暂停或替换工作，无需等所有路线结束。按需安排评审、秘书和下级委派。

## 启动简报

`team brief ROLE [--task NAME]` 和 `team review start optical|mission` 根据记录为新实例写好启动提示，并返回一行 `prompt` 交给它。主导者不必向评审者复述自己的结论。评审第一阶段的简报不包含团队的评价标准、观点和排名（`withheld` 字段列出了哪些），提交第一阶段判断之前 `team review history ID` 会被拒绝。读取历史会记入日志；提交者本人读取历史之前，最终判断会被拒绝（`HISTORY_NOT_READ`）。再次启动同一评审（类型、关注点、对话、设计版本、要求和输入相同，尚无判断）会返回原评审并标明 `reused: true`，重试不会产生重复评审。

`path` 相对于工作区。`prompt` 给出简报的完整路径，在其他文件夹里工作的子智能体也能打开。评审者把判断写入以评审编号命名的文件，再提交：

```sh
os-optics-kit team review submit R1 R1-initial.md --stage initial
os-optics-kit team review history R1
os-optics-kit team review submit R1 R1-final.md --stage final
```

如果都叫 `initial.md`，同一文件夹里的两名评审者会覆盖对方的文件。因此，`team review submit` 会拒绝另一项评审已有的相同文本（`REVIEW_JUDGEMENT_DUPLICATE`，`review` 指出是哪一项）。向同一评审再次提交相同文本，会返回已有的提交记录并标明 `repeated: true`。

### 冻结评审输入

在已初始化的工作区内，将匿名文件放在 `blind/`，第二阶段材料放在 `reveal/`。
这两个专用目录只存普通文件。调用方负责挑选和脱敏，Kit 会复制每个文件，保留原文件名及文件内部的元数据。
链接和工作区记录目录会被拒绝。

1. 主导者执行 `os-optics-kit team review start mission --inputs blind`。
   返回的 `visible.directory` 内含简报和输入副本，`visible.files` 列出相对路径和 SHA-256。
   只把提示词和此目录的只读权限交给评审人。初判简报不含设计树和团队历史。
2. 评审人提交初判后，主导者可用 `os-optics-kit team review history R1 --inputs reveal` 揭示补充材料。
   将 R1 换成实际编号。评审人须以本人身份请求 `team review history R1` 再提交终判。
   所有读者拿到同一份第二阶段材料，重读不会追加文件。
3. `os-optics-kit team review audit R1 --compare delivery` 核对两阶段副本、简报和判词。
   `changes` 列出原目录中新增、缺失或改动的文件。可选的 `--compare` 将相对路径和字节未同时匹配任一阶段输入的
   交付文件列入 `outside_scope`。后到的终表需要另行评审。原有 `final_scope_sha256` 仍绑定当时的输入范围和初判。

`team status` 和审计输出将 `input_state` 与评审独立性、设计变更分开报告。`pending` 表示尚未终判，
`unchanged` 表示冻结输入集合仍与原目录一致，`changed` 表示原目录有变化，`invalid` 表示证据受损。
简报缺失或被替换会阻止提交。未使用 `--inputs` 的新评审只冻结简报和判词（`briefs-only`）。
旧版评审标为 `untracked`。

**宿主职责。** 只挂载当前允许的目录，禁止评审人访问原工作区，由宿主代理执行两条评审命令。
代理将 `OS_OPTICS_REVIEW_DIR` 设为返回的绝对路径 `review_dir` 后，评审人只能请求该评审已揭示的历史，
以及提交宿主事先放入该目录下的 `inbox/initial.md` 或 `inbox/final.md`。团队记录和常规节点命令会被拒绝。
主导者在此绑定之外执行揭示操作。宿主还须限制其他工具、文件访问和环境变量变更。
这些检查不能替代操作系统权限控制，也不能证明评审人实际读过哪些内容。

## 谁做了什么

当智能体宿主在每条命令的环境中证明写入者身份（`DSH_SESSION_ID`，以及可选的 `DSH_OSO_ROOT_SESSION_ID`、`DSH_OSO_PARENT_SESSION_ID`、`DSH_OSO_PRESET`、`DSH_OSO_AGENT_NAME` 和 `DSH_OSO_CONTEXT` = `root`、`fresh` 或 `fork`）时，每条日志事件都会记录为 `actor`。任何宿主都可以设置这些变量；OS Optics Agent 会设置。`team status` 随后在 `observations.reviews` 中逐条报告评审由谁启动、由谁提交、各步骤的顺序以及是否独立，并列出发现的问题：`self-review`（自我评审）、`inherited-context`（继承了主导者对话的子智能体）、`reviewer-changed`（中途更换评审者）、`history-not-read`（未读历史）、`not-staff-reviewer`（写入者的预设不是 `os-optics-staff`）、`other-conversation`（写入者不是启动者所在对话的助手）、`context-not-fresh`（不是新启动的助手）、`reviewer-not-fresh`（写入者在评审之前或期间在记录中做过其他工作，例如另一项评审）；在 `independent: null` 时为 `unattested`（宿主未提供身份）或 `attestation-incomplete`（缺少预设、上下文或对话）。每项评审还报告 `commits_since_start` 和 `mandate_changes_since_start`（账本编号见 `mandate_changes`）：评审启动后新记录或被取代的需求、用户变更、约束或评价标准，意味着该评审不再覆盖当前目标。`project_changes_since_start` 统计此后 Project 哈希与所评审版本（`basis.project_hash`）不同的提交数：当它为 0（为 null 时要求 `commits_since_start` 为 0）且 `mandate_changes_since_start` 为 0 时，评审覆盖当前设计。改动撤销之后，Project 变更数不会归零，此时 `head_is_reviewed_project` 说明最新节点又是所评审的 Project。这些是供主导者和交付物使用的事实，而不是关卡：有问题的评审仍保留在记录中，只是不算独立评审。

`last_review` 旁边是每类最近一次评审的简要统计：`commits_since_review` 只数设计提交，`mandate_changes_since_review` 数要求的变更。要求有变更，说明那次评审没有看到当前目标；这不否定任何计算，已记录的结果保持原样。

## 一次会话

```sh
os-optics-kit team init --brief request.md
os-optics-kit team ledger add criterion "633 nm 均方根波前误差" --layer final
os-optics-kit team route open galilean --intent "负透镜在前，长度最短"
os-optics-kit node solution start galilean --title "Galilean"   # 这条路线在设计树里的方案
os-optics-kit team task open gal-opt --mandate "把 galilean 路线优化到波前目标；停滞时停止"
os-optics-kit team brief tactical-commander --task gal-opt      # 把返回的 prompt 交给新的子智能体
os-optics-kit team review start optical --focus "galilean 还值得继续投入吗？"
os-optics-kit team status                                       # 只给观察，不设阈值
os-optics-kit node status                                       # 方案、里程碑、指标
```

## 不同宿主

| 宿主能力 | 用法 |
| --- | --- |
| 可启动全新上下文的子智能体 | 只把 `prompt` 交给它。评审最适合这样做。 |
| 子智能体会继承对话 | 尽量在新会话中做评审；否则注明评审并非完全独立。 |
| 没有子智能体 | 用 `prompt` 开启新会话，或自己扮演该角色并注明评审不独立。 |
| 可按子智能体限制工具 | 参谋：只读工具；指挥官：授权所需工具；秘书：可启动子智能体。 |

OS Optics Agent 提供 OS Optics lead（主导者）预设和各角色的子智能体预设（`os-optics-staff`、`os-optics-commander`、`os-optics-secretary`），简报会交给已经配好工具的子智能体。Kit 本身无法强制隔离。

## 私有 skill

登记方法时，`--node REF` 在团队设计树中核对并固定证据节点，`--rule VERSION` 记录仅供回放的历史评价规则。
生成的私有 skill 会保留这两项以及适用条件、证据强度和反例。复用方法不会改变设计的物理亲缘或目标。

团队学到的东西属于用户。`team ledger add method` 记录一条经验及其条件、证据强度和反例；`team skill new NAME --scope task|project|user` 把经验整理成带来源的 skill，`team skill promote` 扩大其范围：

- 任务级：`.os-optics/team/skills/`；
- 项目级：`.os-optics/skills/`（OS Optics Agent 会读取；其他宿主可复制或链接）；
- 用户级：`$OS_OPTICS_USER_SKILLS`，默认 `~/.os-optics/skills`（可指向宿主的用户 skills 目录）。

Kit 升级不会改动私有 skill，也没有任何命令会公开发布它们；是否公开贡献由用户决定（`contrib`）。

参考页：`os-optics-kit skills show team`、`skills show design-team`、`skills show optical-review`、`skills show mission-review`、`skills show knowledge`。
