# 用同一批制造误差比较两套设计

[os-optics-kit](../../README.zh-CN.md) · [English](../en/paired-tolerance.md) · 简体中文

假设新设计多过了两件，又丢了一件原本合格的样品。只看总通过数，只能看到净增一件。配对表能列出这三件的编号。只要有一侧的判定未决，该件就保留在总数中，单列为未知，不计入四个确定格。

## 准备两组研究

两组研究选用相同的内置评估器，已完成的样品须保留引擎结果身份。两套 Project 使用相同的光源模型和位姿、目标编号、判据、补偿规则和计算预算。下例假设两者都有名为 L2 的元件和名为 spot_radius 的目标。唯一的制造误差是 L2 沿元件自身光轴的平移，在 ±0.05 mm 内均匀分布。把规格保存为 `spec.json`。

```json
{
  "cohort": "holdout", "samples": 10, "targets": ["spot_radius"],
  "parameters": [{"name": "axial", "unit": "mm", "ops": [
    {"op": "transform", "selector": {"ids": ["L2"]}, "frame": {"component": "L2"},
     "translation_mm": [0, 0, "$value"]}
  ]}],
  "physical_groups": [{"id": "L2.z", "kind": "shared", "limit": 0.05,
    "distribution": {"kind": "uniform"}, "channels": {"value": ["axial"]}}]
}
```

研发时将批次改成 `development`，固定种子，省略承诺文件相关选项。两套设计定稿后，用上面的留出规格，对每个研发种子都传一次 `--development-seed`。第一条命令通过引擎检查两套 Project，然后冻结顺序、规格、件数和判定规则。独立保存返回的承诺摘要，再用返回的种子和摘要替换下方占位符。各步分别使用新的输出目录。

```bash
os-optics-kit compare left.json right.json --commit-holdout seal.json --holdout-spec spec.json --development-seed 7
os-optics-kit tolerance spec.json --base left.json --seed <SEED> --out A
os-optics-kit tolerance spec.json --base right.json --seed <SEED> --replay-samples A --out B
os-optics-kit compare A B --paired --commitment seal.json --commitment-sha256 <DIGEST> --out comparison
os-optics-kit export tolerance-report --tolerance A --pieces --commitment seal.json --commitment-sha256 <DIGEST> --out tables
```

即使标称尺寸不同，第二套设计也复用已保存的实值偏差。比较和导出只读保存结果，无需引擎和 NumPy。限值、种子、单位、绑定、目标门槛、请求、补偿令或汇总记录不一致时，工具可以拒绝配对。承诺文件在指定路径只能创建一次。使用者须保管原始承诺摘要和研究文件，如实列出研发种子，避免用留出结果选型。

研发批次和留出批次的配对比较及 `--pieces` 导出都要求用基准 Project 和参数 `ops` 施加扰动。Python 的 `build(values)` 回调会替代这些编辑，仍可用于常规研究和报告。`--verify-seed` 只验证抽样能否复现，无法证明回调如何施加扰动。

生成留出承诺前，工具检查标称设计在各锁焦工况编辑后的光源。配对时逐件核对原始装配、工况编辑后和最终锁焦时的实际光源。以另一片镜片为参考坐标系时，只要两侧的光源仍相同，就能配对。例如参考镜片绕光轴转半圈会反转横移方向，沿光轴移动则不受影响。缺少光源摘要的旧测量记录，只有在工况没有编辑且调焦明确只移动非光源对象时才可核验。其余情况请用原种子和规格在新目录重新运行。

分组样品在执行时会将请求、项目文件、引擎身份、读数、执行状态和补偿令写入同一份结果摘要 `result_binding_sha256`。若保留完整运行，还会核对运行清单和关键输入输出文件。复制研究时须保留这些文件。缺少摘要的旧记录会提示 `STUDY_UNVERIFIED`，仍可查看常规报告。重新汇总不会补发摘要。摘要能发现误换记录，无法证明有写权限的人未同时替换全部文件。

新分组计划也会为标称件保存结果摘要。对于旧计划中没有摘要的标称件，工具核对原有项目与输入哈希，不会补写摘要。必要的结果摘要缺失或不一致时，聚合会在写入汇总和表格前停止。尚未执行的请求继续列为缺测。恢复时，在原公差命令后加 `--resume`，工具只重新计算受影响的样本，复用其余结果。若需保留损坏文件以便排查，请在副本上恢复。

## 读表和近线复核

在 `compare.json` 查看 `primary` 和 `criteria.decision`。锁焦时若要求装配或策略检查，则采用联合判定。仅要求光学检查时采用光学判定。常规补偿采用补偿后的结果，未求解的件保留为未决。没有补偿时采用原始装配状态的判定。

常规补偿报告还列出以全部请求件数为分母的通过率。求解成功的件按补偿后判定，其余件按原始装配状态判定。未求解件在 `pieces.csv` 中的 `compensated` 一栏留空。分组研究的常规报告会对照汇总文件中的逐件数据核对各阶段计数和回退后的总数。配对比较和 `--pieces` 会根据原始逐件记录重新计算。若有不符，工具会在写文件前停止。

单独复核临界件时，从 `compare.csv` 只复制已复核的行，保留原物理向量和两侧记录的摘要。在一侧或两侧的复核列填入 PASS、FAIL 或 UNKNOWN。为比较命令追加 `--recheck review.csv` 并更换输出目录。`diagnostic.mixed_counts` 展示局部替换后全批次的统计，`primary` 保留原值。工具核对原始记录身份，复核者须确认复测依据和补偿令。

[逐件交换说明](../../skills/optical-design/tools/export/pieces.md)列出了件号、面号、局部坐标、补偿令、读数和可选的外部向导字段。向导平均值使用独立判据，不进入联合判定。

搜索结束后，要在固定条件下测量多套定稿设计，请用[独立评估](independent-evaluation.md)。
