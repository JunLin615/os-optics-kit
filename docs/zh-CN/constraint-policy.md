# 约束来源与路线选择

[优化](optimize.md) · [English](../en/constraint-policy.md) · 简体中文

省略 `policy` 时，优化按规格中的目标和约束计算。单独运行 [DFX 检查](dfx.md) 不会影响优化。
加入 `policy` 后，可以为一条路线选择指标，标明依据，并指定 DFX 规则的用途。来源字段沿用
[团队台账](design-team.md)的用语，可以引用台账条目 ID 或具体文档。Kit 不会根据来源推断用户是否同意采用某条限制。

## 选择路线

把下面的对象作为 `policy` 加入[扩束器优化规格](../../cases/interop-optimization/studies/optimize-expander.json)。
本例的两条路线都以减小发散角为目标，只有工程路线采用额外的上限。

```json
{
  "route": "brief",
  "terms": {
    "divergence": {"origin": "user", "source": "L1", "layer": "final", "routes": ["brief", "engineering"]},
    "collimated": {"origin": "internal", "source": "L2", "layer": "proxy", "routes": ["engineering"]}
  }
}
```

如提供 `terms`，须逐一列出全部目标和约束的名称。每一项都要给出 `origin`（用户 `user`、外部 `external`、
内部 `internal`）、`source`、`layer`（最终指标 `final`、代理指标 `proxy`、诊断 `diagnostic`）和非空的
`routes`。优化器会从求值请求和残差中排除本路线未启用的项及诊断项。调整其他路线的成本、良率代理或
限值不会改变当前目标。省略 `terms` 可保留原规格的全部优化项。结果仍会标明哪些指标是代理。

## 指定 DFX 规则的用途

下例为有实体镜片的设计添加只读中心厚度检查。`process` 指定玻璃模压工艺的限值。理想薄透镜没有可测量的实体。

```json
{
  "route": "brief",
  "dfx": {
    "profile": "public-screening",
    "process": "PRECISION_GLASS_MOLDING",
    "rules": {
      "FAB.CT.MIN": {
        "origin": "external", "source": "Process note 2", "layer": "diagnostic",
        "routes": ["brief"], "use": "diagnostic"
      }
    }
  }
}
```

`profile` 默认使用内置的公开筛查配置。配置及可选的 `overlays` 各层可写内置名称、相对于规格的文件或表格目录，
也可直接内联配置。建议用十进制字符串表示精确限值。`lenses` 可按元件 ID 限定检查对象。DFX 检查器提供
对象、测量单位、适用范围、限值和原始结论。路线仅使用已启用且适用的对象。任一对象明确违反限值即可判定未满足。
当限值缺失、边界未决、需要人工复核或没有适用读数时，如无确切违反记录则结果为未知。
公开筛查值不代表供应商认可。只有显式指定决策用途，违反建议值才会产生代价或导致淘汰。

| `use` | 对当前路线的作用 |
| --- | --- |
| `diagnostic`（默认） | 只记录证据，保持排序、可行性及补偿结果。 |
| `soft` | 将有证据的最大缺口作为单侧目标。读数未知时标为 `skipped`，不增加损失。 |
| `hard` | 要求最小裕量非负。数值未知时，该候选无法入选。 |
| `acceptance` | 补偿结束后检查实际单件，要求 `layer: final`。不进入标称优化或调焦搜索。 |

诊断层只能用于诊断。软目标与硬门禁的 `scale` 是正数，单位与指标一致，中心厚度使用 mm。
软目标的 `weight` 是无量纲正数。两者都默认为 1。适配器沿用优化规格的聚合方式。
有界读数采用能证明结论的端点与限值的距离。严格不等式在等号处也按 DFX 的精确比较判定。
部分规则还需要额外的公差或装配计划输入，仅凭 Project 无法测得。

在 Python 中，从 `os_optics_kit.constraint_policy` 导入 `load_policy`，调用
`load_policy(raw).evaluate_unit(project)` 检查实际制造或补偿后的 Project。该入口默认接受内联或内置配置。
返回的 `outcome` 是 `PASS`、`FAIL`、`UNKNOWN`，无适用的逐件规则时为 null。

## 复核选线依据

- `spec.json` 冻结工艺配置的各层。`result.json` 关联来源、路线、层级、策略摘要值及入选评估序号。
  完整且可行的评估中，目标值最低者入选，并列时取最早的一次。`history.jsonl` 保留每次评估的
  `policy.checks` 和 `policy.excluded_by` 实际排除依据。未完整计算的探测点不参与选线。
- `optimize --record-route` 将决策和来源引用追加到团队已有的同名路线。可用 `--workspace` 指定工作区。
  该操作保持路线状态不变。
- 参数化设计工作流脚本接受 `--policy FILE`，Python 入口为 `run_workflow(..., policy=...)`。
  此处 `terms` 列出全部工作流目标 ID。`workflow.json` 保留引擎原始结果。显式选线时，每项扫描分别列出
  通过所选目标及硬门禁的样本，按软目标的加权平方损失升序排列，并列时保持输入顺序。仅诊断时不增加排名。
