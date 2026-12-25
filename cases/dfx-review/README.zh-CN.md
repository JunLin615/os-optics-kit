# 光学目标满足，却很难制造的聚光镜

[English](README.md) · 简体中文

两片透镜把波长 633 nm、束腰半径 2.5 mm 的激光束聚成 RMS 半径 9 µm 的光斑。光学目标满足，因此运行结果不会提示玻璃有问题。
问题正在玻璃上：这个设计特意留下了一些缺陷，供 `os-optics-kit dfx check` 查出。

- **L1**：双凸 N-BK7 透镜，外径 20 mm，厚 8.1 mm，半径 ±15 mm。边缘几乎成刀口，19.4 mm 的通光口径几乎到边。
- **L2**：同样外径的 F2 弯月透镜，中心只有 1.2 mm 厚，位于 L1 后方 0.1 mm。
- 增透膜写明适用于 0° 到 15°。镜筒用内径 19 mm 的压圈固定透镜。

![三维视图：激光光源、厚双凸透镜、其后的薄弯月透镜和焦面](images/iso.png)

![沿光轴的截面：L1 的锐边、薄的 L2 和到焦点的光线](images/section.png)

## 运行

```bash
os-optics-kit cases copy dfx-review --dest .
cd dfx-review
os-optics project run project.json --out-dir run
os-optics results targets run
```

| 目标 | 数值 | 界限 | 评估 |
| --- | --- | --- | --- |
| `spot_rms` | 0.00892 mm | ≤ 0.02 mm | MET |

已用 os-optics 0.19.0 验证。运行状态为 OUT_OF_MODEL_SCOPE，因为高斯光束模型无法描述这个有像差的焦点。目标读取的是追迹的光瞳光线。

## 检查可制造性

这项检查是单独的一步，由你自己执行。任何运行和 `cases verify` 都不会调用它。

```bash
os-optics-kit dfx check run --requirements data/requirements.json --out dfx
```

它以已保存的运行为来源，因为入射角取自运行中的光线。`data/requirements.json` 写明压圈的开口。DFM 为 WARNING，`dfx/dfx.md` 中有
以下十行 ADVISORY：

| 规则 | 对象 | 实测 | 限值 | 含义 |
| --- | --- | --- | --- | --- |
| `FAB.ET.BLANK.MIN` | L1 | -0.476 mm | ≥ 0.7 mm | 磨边前直径大 1 mm 的毛坯已经没有边缘 |
| `FAB.ASPECT.MAX` | L2 | 16.7 | ≤ 10 | 外径与厚度之比：抛光时透镜会变形 |
| `FAB.CA.MARGIN.MIN` | L1/S1 | 0.3 mm | ≥ 1.0 mm | 通光口径外的玻璃太少 |
| `FAB.CA.MARGIN.MIN` | L1/S2 | 0.3 mm | ≥ 1.0 mm | 后表面相同 |
| `FAB.CA.RATIO.MAX` | L1/S1 | 0.97 | ≤ 0.90 | 通光直径与外径之比 |
| `FAB.CA.RATIO.MAX` | L1/S2 | 0.97 | ≤ 0.90 | 后表面相同 |
| `FAB.CA.MOUNT.MIN` | L1/S1 | -0.2 mm | ≥ 0 mm | 压圈遮住通光口径最外侧的 0.2 mm |
| `FAB.CA.MOUNT.MIN` | L1/S2 | -0.2 mm | ≥ 0 mm | 后表面相同 |
| `FAB.AOI.RANGE` | L1/S2 | 5.22° | ≤ 0° | 光线达到 20.2°，膜层只写到 15° |
| `FAB.AOI.RANGE` | L2/S1 | 4.78° | ≤ 0° | 光线达到 19.8° |

这些限值是公开的典型能力和明示的假设，不是供应商的答复。角度只对记录的光线成立，它们只到 2.9 mm，而通光半径是 9.7 mm。光束更大时，
膜层上的角度也更大。需要装配计划的各行为 `NOT_EVALUATED`，因此 DFA 为 UNKNOWN。

## 过短的隔圈

`data/short-spacer.json` 是同一设计，但 L2 近了 0.2 mm，相当于隔圈做短了。两片透镜在光轴上重叠 0.1 mm。

```bash
os-optics-kit dfx check data/short-spacer.json --family dfa --out dfx-spacer
```

| 规则 | 对象 | 实测 | 限值 | 结论 |
| --- | --- | --- | --- | --- |
| `DFA.OVERLAP` | L1+L2 | 1 | ≤ 0 | FAIL |

`os-optics project run` 会以同样的发现项（`OPTICAL_BODIES_OVERLAP`）拒绝这个 Project。

各限值、出处和其他规则见 [DFX 指南](https://github.com/JunLin615/os-optics-kit/blob/main/docs/zh-CN/dfx.md)。
