# FAREMA 实验控制参数

默认的自主设计模式开放全部组件。主导者仍按任务选择是否调用，实际执行情况以会话轨迹为准。
用户的明确决定、用户主导模式、工具权限、物理验收标准和停止操作始终有效。

## 运行一组实验

每组用新的工作区和宿主进程。以下命令在 Kit 仓库根目录执行。先只读预览，再把 UTF-8 文件的
**JSON 内容**放入启动宿主的环境变量。工作区里的配置文件不会自行生效，也不会改动全局设置。

```powershell
os-optics-kit mode farema --config docs/farema/L3.json
$env:OS_OPTICS_FAREMA = Get-Content -Raw -Encoding utf8 docs/farema/L3.json
os-optics-kit mode farema
os-optics-kit mode
# 在这个终端启动配套宿主。实验结束后清除覆盖。
Remove-Item Env:OS_OPTICS_FAREMA
```

```sh
export OS_OPTICS_FAREMA="$(cat docs/farema/L3.json)"
os-optics-kit mode farema
# 在这里启动配套宿主。
unset OS_OPTICS_FAREMA
```

| 分组 | 协作方式 | 使命参谋初判前能看到的内容 |
| --- | --- | --- |
| [L0](../farema/L0.json) | 单智能体，可并行数值计算 | 无使命评审 |
| [L1](../farema/L1.json) | 常规多智能体，可共享笔记和做普通技术检查 | 无 FAREMA 评审 |
| [L2](../farema/L2.json) | 完整 FAREMA | 原始需求、确认过的变更、外部约束及原始证据 |
| [L3](../farema/L3.json) | 与 L2 相同 | 增加既往记录、被替代的标准、路线和主导者关注点 |

比较 L2 和 L3 时，固定需求、证据内容、工具、预算、角色和评审轮次。两组均先提交初判，再读取历史、
提交复判。使用 `review start --inputs DIR` 时，L3 的全部历史附件应在初判时给出。
`full_history` 覆盖 Kit 记录的历史，私人对话和未登记文件不会自动进入简报。
`history_at_start` 指披露时点，`independent` 仍按评审人身份和提交顺序判定。

## 单独关闭组件

复制 L2 只改一个字段，也可以只给 `{"optical_review":false}`。未填字段沿用 L2 默认值。
未知字段、重复键、枚举拼写错误或把布尔值写成数字都会报错。`team_arch` 选择前两组时，
团队相关组件统一失效，`unattended` 仍可独立选择。以回执里的 `effective` 为准。

| 参数 | 默认值 | 调整后的行为 |
| --- | --- | --- |
| `unattended` | `true` | 关闭后允许主导者提问，助手原有权限不变。 |
| `team_arch` | `"farema"` | `"off"` 为单智能体，`"conventional_ma"` 为常规协作。 |
| `role_isolation` | `true` | 关闭后光学评审共享团队背景，宿主放宽任务板及派发隔离。使命材料披露时点仍单独控制。 |
| `secretary_handoff` | `true` | 关闭秘书角色与书面交接，持续任务仍能按授权交给下一实例。 |
| `task_persistence` | `true` | 关闭后同一任务仅允许一个登记实例，原有记录留存供审计。 |
| `optical_review` | `true` | 关闭光学参谋评审。 |
| `mission_review` | `"staged"` | `"off"` 关闭使命评审，`"full_history"` 提前披露历史。 |
| `host_guard` | `true` | 关闭团队提醒和自动补发评审。停止、权限、无人值守和隔离分别管理。 |
| `method_inheritance` | `true` | 关闭后可归档方法证据，简报和台账列表不再带入方法，也停用 Kit 私有技能和宿主的项目私有技能提供器。 |

## 留证和边界

保存 `mode farema` 的回执、实际设计模式、宿主和 Kit 版本，以及实际调用、人工介入和审查轨迹。
摘要为有效配置按键排序、无空白 JSON 的 UTF-8 字节的 SHA-256。团队首条事件保存请求值与生效值，
评审材料也绑定配置摘要。换组使用新设计或新工作区，回看旧组时需还原其配置。

Kit 控制团队命令、简报和记录。宿主侧的委派、提问和自动纠偏由配套的 OS Optics Harness 执行。
使用其他宿主时要单独核实工具控制。建议使用全新的用户资料目录，避免带入无关技能、
自选角色和既往会话。开关无法拦截任意脚本、手工复制、外部程序或模型自身的记忆。
关闭或缺席的评审不能记作已通过，也不能代替用户明确豁免。
