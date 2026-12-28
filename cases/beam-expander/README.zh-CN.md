# 目录扩束器

[English](README.md) · [智能体案例说明](CASE.md)

两片 N-BK7 平凸透镜（焦距分别为 50 和 100 mm，直径 12.7 mm）将波长 780 nm 的高斯光束扩束近两倍。
在标准空气中，保持两片透镜间距 152.841 mm，输入束腰半径为 1 mm，输出束腰半径为 **1.99622 mm**。

目录版本 2026-12-03.1 给出 N-BK7 相对于空气的折射率，色散公式使用空气中的波长。此处采用与参考空气一致的
20 °C 和 101325 Pa。真空中玻璃与外界介质的折射率之比更大，两片透镜的光焦度都增大，原间距下焦平面不再重合。
仅将 `environment.pressure_pa` 改为 `0`，束腰半径便降至 1.97410 mm，低于保持不变的下限 1.97616 mm
（目标 UNMET，运行 FAIL）。

![三维视图：光源 SRC、目录透镜 L1 与 L2、`output` 面与追迹光束](images/iso.png)

![沿透镜光轴的截面：L1 聚焦光束，L2 将其准直，`output` 面接收扩束后的光束](images/section.png)

两幅图都是引擎对 `project.json` 一次运行的无浏览器快照：`os-optics view run --no-browser --snapshot DIR` 加 `--views iso --size 960x540` 运行一次，再加 `--section ALL --frame=scene --size 1200x420` 运行一次。
在 kit 检出目录中，`os-optics-kit cases images beam-expander` 会按 `images.json` 中的记录原样重新渲染这些视图。

## 运行

离线运行前，请先同步 `expected.json` 指定的版本。直接同步可能下载其他版本。
即使设置 `OPENSCI_CATALOG_CHECK_INTERVAL=0`，验证也会使用本机已有的案例指定版本。
材料和候选产品查询使用当前启用的版本。若启用的是其他版本，请在查询前用
`os-optics catalog use 2026-12-03.1` 切换。

```bash
os-optics-kit cases copy beam-expander --dest .
cd beam-expander
os-optics catalog sync --release 2026-12-03.1
os-optics-kit cases verify beam-expander
os-optics catalog material N-BK7 --at-nm 780 --thickness-mm 4.8
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results monitors run
```

## 结果

| 目标 | 数值 | 界限 | 评估 |
| --- | --- | --- | --- |
| `expanded_waist` | 1.99622 mm | 1.99612 mm ± 1 % | MET |

原设计在 os-optics 0.19.0 上运行完成，状态为 PASS。根据 N-BK7 内透射率数据插值得到 780 nm 处的体吸收系数
0.000151424 mm⁻¹。两片透镜中心厚度之和为 4.8 mm，不计表面损耗时内透射率为 99.9273 %。输入功率为 1 mW 时，
`output` 观测面状态为 PASS，**已追迹功率为 0.959898 mW**。由于仍有未追迹的反射光，功率状态为
`BOUNDED`（`power_complete: false`，上界为 0.960318 mW）。

## 更换透镜并恢复准直

`studies/` 中的研究文件通过 `os-optics-kit edit` 与 `os-optics-kit sweep` 按 ID 修改设计：

| 步骤 | 设计 | `expanded_waist` | 尺寸目标 |
| --- | --- | --- | --- |
| 把 L2 换成熔融石英透镜，f = 100.3 mm | `swapped.json` | 1.4420 mm | FAIL |
| 沿光束扫描 L2，−1 … +2 mm，12 个样本 | `l2-sweep/` | 0.7327 … 2.0099 mm | 5 个 PASS，7 个 FAIL |
| 按最佳位移 +0.54 mm 移动 L2 | `final.json` | 1.99691 mm | PASS |

换镜后束腰半径未达标，此时输出面上的 1/e² 光束半径为 2.0102 mm。整个扫描过程中，后者
（`output_beam_radius`）始终在容差范围内。近似准直光束的束腰位置可移动数米，而固定观测面上的半径变化很小。
位移 +0.54 mm 时两个尺寸目标均达标，但熔融石英缺少 780 nm 处的体损耗数据（`BULK_LOSS_NOT_ESTABLISHED`），
因此输出功率和最终运行的验证状态仍为 UNKNOWN。
