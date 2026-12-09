# 通用 LCOS 相位调制器上的 +5 阶涡旋

[English](README.md) · [智能体案例说明](CASE.md)

一束 532 nm 高斯光（1 mW，束腰半径 0.5 mm 位于器件上，正入射）照到一台通用反射式 LCOS 相位调制器：
1920 × 1200 像素、8 µm 像素间距、填充因子 0.9555、256 个驱动电平线性覆盖 2π、未声明反射率。器件是
kit 的 profile `lcos-phase-1920x1200-8um`，用 `os-optics-kit modulator place` 放置，以驱动电平显示
+5 阶涡旋 `5·atan2(y, x)`。图案文件 `slm-vortex.npy` 不提交：`patterns.json` 保存生成配方，
`project.json` 绑定它的 SHA-256。

![三维视图：光源 LASER、正对它的调制器 SLM 以及光源后方的平面 OUT](images/iso.png)

引擎的调制器分析在器件后放一个理想 f = 100 mm 透镜，返回后焦面场。涡旋把聚焦光斑变成一个环；
`check_vortex.py` 把环直径与连续高斯涡旋 `exp(−r²/w²)·exp(ilφ)` 的独立 Hankel 积分对比，
该积分不考虑像素和器件边缘。

![+5 阶涡旋的后焦面辐照度与 Hankel 参考环](images/focal-ring.png)

## 运行

```bash
os-optics-kit cases copy slm-vortex-fourier --dest .
cd slm-vortex-fourier
os-optics-kit cases patterns slm-vortex-fourier --dest .
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
python check_vortex.py check --out checks
```

## 检查结果

| 检查 | 引擎 | 参考 | 结论 |
| --- | --- | --- | --- |
| 环直径，l = +5，f = 100 mm | 183.49 µm | Hankel 183.56 µm（−0.04 %） | 在 1 % 以内 |
| 绕环相位缠绕数 | +5.0 | +5 | 一致 |
| 反向涡旋（l = −5） | −5.0，环相同 | −5 | 一致 |
| 8 像素闪耀光栅，沿 +X 上升 | +0.830 mm | λf/P = +0.831 mm | 在一个 5 µm 焦面采样以内 |
| 8 像素闪耀光栅，沿 +X 下降 | −0.830 mm | −0.831 mm | 另一侧，在一个采样以内 |
| 历史运行的 1920 × 1080 器件 | 183.49 µm | 183.56 µm | 环相同，器件区分 |
| 重跑 `run/project.json` | 哈希相同 | — | 一致 |
| 切换到合成产品 `OS-OPT-TEST-SLM-1920X1200-8UM` | 场与功率账目相同 | — | 来源记录指向该产品 |

环直径取焦面 u 轴剖面上两个辐照度峰之间的距离。1920 × 1080 器件像素间距相同，光束只照亮中心，
所以环相同；案例把它作为单独的 profile 保留，而不是给 1920 × 1200 器件换个标签。

## 结果

| 目标 | 数值 | 界限 | 评估 |
| --- | --- | --- | --- |
| `reflected_direction_u` | 0 | ± 0.001 | MET |
| `reflected_direction_v` | 0 | ± 0.001 | MET |
| `reflected_power` | 有界，≤ 0.9555 mW | 0.9–1 mW | INDETERMINATE |

功率目标按设计为 INDETERMINATE，原因有二。光线追迹只把它从器件跟踪出的光束功率给成上界 0.9555 mW
（填充因子乘入射功率；原因 `MODULATOR_DIFFRACTION_IN_ANALYSIS`）：像素晶格（填充因子小于 1）和涡旋把光散到
光线追迹不跟踪的方向。并且器件没有声明反射率，所以衍射分析把输出功率报告为一个已证明的区间（0 到 0.9555 mW，
原因 `REFLECTANCE_NOT_STATED`），而不是编造一个值。相对功率（0.9555 的输出比例、焦面分布）是已知的。

用 os-optics 0.16.0 验证（无 catalog）；执行状态 COMPLETED。模型是像素化器件的标量 Fraunhofer
衍射：不含像素串扰（边缘场效应），不含偏振依赖。图案保存整数驱动电平，因此其 SHA-256 在各平台上
相同，除非某个像素的 `atan2` 相位恰好落在电平边界一个 ulp 以内。
