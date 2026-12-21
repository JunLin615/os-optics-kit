# 设计团队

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
| 评审 | 两阶段独立评审：`reviews/R1/brief-initial.md`、`initial.md`、`brief-history.md`、`final.md`。 |
| Skills | 任务级私有 skill；项目级和用户级见下文。 |

## 角色

`os-optics-kit team role list` 与 `team role show ROLE` 打印角色卡。

- **主导者**：掌握根目标，选择路线并分配投入；用户的要求未满足时持续探索新的初始结构（自己定的标准不拖延交付）；按授权委派；随时可自行查看原始结果；发起评审并做决定。
- **光学参谋**：独立评审技术路线、设计树和背后的物理；提出新结构和实验，但不动手实现。可选方法（逐面诊断、新结构公平评价、结构变异、跨构型嫁接、参数空间映射、多样性存档）是菜单，不是清单。
- **任务参谋**：独立检查团队是否仍在解决用户真正的问题。先只依据用户原话和原始结果独立判断，再与团队的标准历史和投入分配对比。
- **战术指挥官**：使用 kit 工具自主完成一项授权任务，并留下交接说明。
- **秘书**：在主导者授权范围内整理记录、交接和实例接替；不决定战略。

## 启动简报

`team brief ROLE [--task NAME]` 和 `team review start optical|mission` 根据记录为新实例写好启动提示，并返回一行 `prompt` 交给它。主导者不必向评审者复述自己的结论。评审第一阶段的简报不包含团队的评价标准、观点和排名（`withheld` 字段列出了哪些），提交第一阶段判断之前 `team review history ID` 会被拒绝。读取历史会记入日志；提交者本人读取历史之前，最终判断会被拒绝（`HISTORY_NOT_READ`）。再次启动同一评审（类型和关注点相同、由同一对话启动、尚无判断）会返回原评审并标明 `reused: true`，重试不会产生重复评审。

## 谁做了什么

当智能体宿主在每条命令的环境中证明写入者身份（`DSH_SESSION_ID`，以及可选的 `DSH_OSO_ROOT_SESSION_ID`、`DSH_OSO_PARENT_SESSION_ID`、`DSH_OSO_PRESET`、`DSH_OSO_AGENT_NAME` 和 `DSH_OSO_CONTEXT` = `root`、`fresh` 或 `fork`）时，每条日志事件都会记录为 `actor`。任何宿主都可以设置这些变量；OS Optics Agent 会设置。`team status` 随后在 `observations.reviews` 中逐条报告评审由谁启动、由谁提交、各步骤的顺序以及是否独立，并列出发现的问题：`self-review`（自我评审）、`inherited-context`（继承了主导者对话的子智能体）、`reviewer-changed`（中途更换评审者）、`history-not-read`（未读历史）、`not-staff-reviewer`（写入者的预设不是 `os-optics-staff`）、`other-conversation`（写入者不是启动者所在对话的助手）、`context-not-fresh`（不是新启动的助手）、`reviewer-not-fresh`（写入者在评审之前或期间在记录中做过其他工作，例如另一项评审）；在 `independent: null` 时为 `unattested`（宿主未提供身份）或 `attestation-incomplete`（缺少预设、上下文或对话）。每项评审还报告 `commits_since_start` 和 `mandate_changes_since_start`（账本编号见 `mandate_changes`）：评审启动后新记录或被取代的需求、用户变更、约束或评价标准，意味着该评审不再覆盖当前目标。`project_changes_since_start` 统计此后 Project 哈希与所评审版本（`basis.project_hash`）不同的提交数：当它为 0（为 null 时要求 `commits_since_start` 为 0）且 `mandate_changes_since_start` 为 0 时，评审覆盖当前设计。这些是供主导者和交付物使用的事实，而不是关卡：有问题的评审仍保留在记录中，只是不算独立评审。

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

团队学到的东西属于用户。`team ledger add method` 记录一条经验及其条件、证据强度和反例；`team skill new NAME --scope task|project|user` 把经验整理成带来源的 skill，`team skill promote` 扩大其范围：

- 任务级：`.os-optics/team/skills/`；
- 项目级：`.os-optics/skills/`（OS Optics Agent 会读取；其他宿主可复制或链接）；
- 用户级：`$OS_OPTICS_USER_SKILLS`，默认 `~/.os-optics/skills`（可指向宿主的用户 skills 目录）。

Kit 升级不会改动私有 skill，也没有任何命令会公开发布它们；是否公开贡献由用户决定（`contrib`）。

参考页：`os-optics-kit skills show team`、`skills show design-team`、`skills show optical-review`、`skills show mission-review`、`skills show knowledge`。
