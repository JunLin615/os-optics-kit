# 用已存公差样本诊断联合失效

[研究](studies.md) · 简体中文 · [English](../en/sensitivity-interventions.md)

用 `sensitivity --intervene` 对同一批样本做两次比较。消除一组误差后，沿用每件原来的焦令能否改善结果？
允许每件重新调焦，又会救回或损失哪些样本？

## 复现比较

在仓库中将下面的配置保存为 `groups.json`。示例使用公开的扩束聚焦系统。

```json
{
  "groups": {
    "control": [],
    "axial": ["L2_axial"],
    "waist": ["source_waist_radius"],
    "both": ["L2_axial", "source_waist_radius"]
  },
  "command_steps": {"refocus": {"value": 10, "unit": "um"}},
  "command_bias": {"refocus": {"value": -1, "unit": "um"}}
}
```

```sh
os-optics-kit tolerance cases/expansion-focus/studies/tolerance_expander_refocus.json --out tol --no-plots --no-report
os-optics-kit sensitivity groups.json --intervene tol --out diagnosis
os-optics-kit study aggregate diagnosis
```

Python 入口为 `os_optics_kit.study.interventions.run_interventions(spec, source, study_dir)`。
输入应为用编辑操作生成的研发公差研究。仅保存 Python 构建函数的名称无法重放该函数。
输出目录要与原公差研究及可选的局部灵敏度研究分开，即使用了 `--overwrite` 也应如此。
标为 `"cohort": "holdout"` 的留出集不能用于诊断。

独立抽样使用参数名，物理分组抽样使用完整的组 ID。例如，径向偏心归零时会同时消除两个通道和绑定在通道上的全部参数偏差。
其余偏差、参数单位、编辑顺序、目标、评估模式、引擎构建和目录版本均保持一致。只读原研究。
空列表表示原样重追，方便核对重复性。

生成干预计划时，程序会对照原请求和计划核验来源记录。汇总时会对干预记录做同样的检查，无需再访问原研究目录。
对于物理分组或按工况锁焦的研究，若误拷其他样本的读数，或缺少执行时的结果校验值，程序会以
`STUDY_UNVERIFIED` 停止比较。可续跑相应研究，重新评估受影响的样本。研究只完成一部分时，尚无记录的样本仍记为 `UNKNOWN`。

## 逐件读结果

每个请求对应一个原样本的一种干预。额外的标称请求不参与判件统计。
`max_evaluations` 限制含标称在内的请求数。求解与锁焦重追增加的引擎调用计入 `study.json`
的 `budget.runs_max`。可先用 `--plan-only`，再用 `study run diagnosis` 执行，中断后用 `--resume` 续跑。
汇总只读已存基线和重追结果，不重新求焦或抽样。

| 阶段或对照 | 比较内容 |
| --- | --- |
| `as_built` | 未启用补偿时，对照干预前后的装成状态。 |
| `held` | 对干预后的样本应用原样本的补偿偏移或各工况原焦令。 |
| `recompensated` | 对干预后的样本按原目标重新做有界求解。 |
| `adjusted` | 以零为起点量化原令，再施加偏置。 |
| `feedback` | 从保持原令到重补偿的得失。 |
| `command_effect` | 从保持原令到量化和偏置后的得失。 |

有补偿时，各阶段分别与原样本的补偿后结果比较。`command_steps` 和 `command_bias`
按补偿器名指定偏移，使用该补偿器的单位。多工况按工况名指定绝对焦令，单位为 mm。
也可显式指定兼容单位。步长须为正，按最近格点取整，正好居中时取偶数倍。未列出的命令维持原值。
只有显式调整后的诊断可以离开离散候选网格，行程边界仍然生效。
`adjusted:off_grid` 列出这些工况。缺令或越界不会按零位执行。求解失败时即使装成状态通过，补偿对照仍记未决。

按 `source_id` 和干预名称查 `table.csv`。请求 ID 指向 `samples/<id>/sample.json` 里的完整记录。
在 `summary.json` 的 `groups.<name>.contrasts` 读取逐件四格表。明确失效转通过才计为新过，反向计为丢件。
未决配对保留在分母中并列入 `unknown_ids`，退出码为 2。`net_gain` 是明确配对中新过件数减丢件数。
`losses_vs_subset` 列出消除较少误差时通过、消除更多误差反而失效的样本。

`failed` 和 `unresolved` 分别列出失效与未决的工况和目标。单个项目没有工况时工况为空，
装配或约束策略检查的目标为空，类型由 `check` 标明。`overlap` 按分量统计重合失效，列出多项同时失效的样本。
只有其他分量全部判明，才能将某项失效记为独占失效。`worst` 按指标和单位分别列出已判明分量中最小的有符号裕量。
`worst_changes` 列出干预前后的最差场及裕量改变。负裕量表示越线，零值按指定比较符判定，缺测不能算作通过。

## 复查局部近似

可在 `groups.json` 中增加 `"local_sensitivity": "local"`，指定相对于配置文件的有限差分研究目录。
标称项目、评估模式、单位、参数名和编辑操作需一致。`local_check` 对每个共有目标，将各归零参数的标称导数
乘以原偏差的相反数，再求和得到预测变化。用装成状态的实际重追变化复查，残差为重追值减预测值，
使用目标单位。`opposite_sign_ids` 给出变化方向反号的样本。缺少导数或目标不可用时，对应比较留空。

整组归零属于反事实模拟，可能消除原有的误差抵消效应，组合增益也未必等于各组增益之和。
做决策前应核对实际丢件和未决件。该命令不会改动设计参数、量产公差或优化目标。
