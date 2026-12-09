# 通用微镜器件的衍射级次

[English](README.md) · [智能体案例说明](CASE.md)

一束 532 nm 高斯光（1 mW，束腰半径 0.2 mm）照到一台通用数字微镜器件：1920 × 1080 个微镜，
7.56 µm 间距，填充因子 0.92，微镜绕 45° 对角线 ±12° 翻转，声明的镜面反射率为 0.88。器件是 kit 的
profile `dmd-1920x1080-7.56um`，用
`os-optics-kit modulator place --reflectance 0.88 --face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45` 放置：
光束在翻转对角线所在平面内、偏离器件法线 24° 入射，所以 on 态微镜的光沿器件法线射出，off 态微镜的光
偏离法线 48° 射出。器件以二值图案显示 8 列周期的条纹（4 列 on、4 列 off）；`dmd-stripes.npy` 由
`patterns.json` 重新生成，并在 `project.json` 中以 SHA-256 绑定。

![三维视图：光源 LASER、微镜器件 DMD 以及位于 on、off 方向上的平面 ON 和 OFF](images/iso.png)

条纹把光分成一组衍射级次：沿器件 X 轴间隔 λ/(8·间距)，沿 Y 轴间隔 λ/间距。级次聚集在 on 方向和
off 方向附近，每一簇由单个倾斜微镜的包络加权。级次 (p, q) 表示从平面反射方向起沿 X 走 p 步、
沿 Y 走 q 步。

![条纹的衍射级次：引擎给出的功率画在其方向余弦处，独立参考中最强的十个用圆圈标出](images/order-map.png)

## 运行

```bash
os-optics-kit cases copy dmd-diffraction-orders --dest .
cd dmd-diffraction-orders
os-optics-kit cases patterns dmd-diffraction-orders --dest .
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40,6
python check_orders.py check --out checks
```

## 检查结果

`check_orders.py` 把引擎结果与一个独立的平面波阵列因子 × 倾斜微镜包络（边长为 间距·√填充因子 的
方形微镜）对比。每个微镜状态各自守恒光通量：单独一个状态射入传播级次的功率等于其微镜接收的光（填充因子 ×
该状态所占列的比例），两个状态相干叠加，传播级次合计等于填充因子。

| 检查 | 引擎 | 参考 | 结论 |
| --- | --- | --- | --- |
| 全部 on：方向 | 沿法线 | 反射定律 | 在 1e-13° 以内 |
| 全部 on：`ON` 上的功率 | 至多 0.8096 mW（上界） | 1 mW × 0.92 × 0.88 | 上界一致 |
| 全部 off：方向 | 偏离法线 48.000° | 反射定律 | 在 1e-13° 以内 |
| 左半 on、右半 off，0.05 mm 光束照在分界上 | on 簇 0.4591，off 簇 0.4609 | 各 0.46（0.5 × 填充因子） | 在均匀图案越界泄漏的 0.0052 以内 |
| 最强级次 (32, −4) | 0.20716 | 0.20720 | 在 1 % 以内（此处 0.02 %） |
| 次强级次 (33, −4) | 0.08998 | 0.09000 | 在 1 % 以内（此处 0.02 %） |
| 最强十个级次的方向 | 光栅方程 | — | 在 1e-9 以内 |
| 3000 mm 处（10.6 个瑞利距离）9 mm 孔径对准 (32, −4) | 0.207164 | 该级次功率 | 在 0.1 % 以内，`KNOWN` |
| 孔径移到通往 (33, −4) 的中点 | 7.2e-5 | 级次之间 | 低于该级次的 0.1 % |
| 孔径对准 (33, −4) | 0.089983 | 该级次功率 | 在 0.1 % 以内 |
| 120 mm 处 0.3 mm 孔径（瑞利距离以内） | — | 近场 | `OUT_OF_MODEL_SCOPE`（`COLLECTION_NOT_FAR_FIELD`） |
| 收集光路中放一个吸收平面 | 被拒绝 | — | `MODULATOR_FIELD_COLLECTION_OBSTRUCTED` |
| `ON` / `OFF` 移到 3000 mm（角半径同为 0.05） | 收集功率 ≤ 光线追迹的上界 | 光线追迹上界 | 见下文 |
| 去掉反射率（`set_value` 设为 null） | 相对功率不变；列出级次 ≤ 0.8847 mW，有界 | 0.7786 mW / 0.88 | `REFLECTANCE_NOT_STATED` |
| 用 `modulator place` 重建 | `project.json` 相同 | — | 数值在 1e-9 以内 |
| 重跑 `run/project.json` | 哈希相同 | — | 一致 |
| 切换到合成产品 `OS-OPT-TEST-DMD-1920X1080-7P56UM` | 级次与功率账目相同 | — | 来源记录指向该产品 |

级次行中的功率相对于入射到阵列上的功率。收集计算把每个方向直接投影到平面上，这只在器件上光束的远场成立
（沿光斑拉长方向的瑞利距离约 283 mm）：在 3000 mm 处引擎给出的误差上界为 0.0043，低于其限值 0.01。

## 光线追迹与衍射

光线追迹跟踪一束 on 光和一束 off 光，并且只把它们的功率给成上界（光斑份额 × 填充因子 × 反射率；原因
`MODULATOR_DIFFRACTION_IN_ANALYSIS`）：微镜阵列是一块闪耀光栅，把光送进光线追迹不跟踪的级次。衍射分析计算这些
级次。把 `ON` 和 `OFF` 沿各自轴线移到 3000 mm：

| 图案 | 平面 | 光线追迹上界 | 收集功率（衍射） |
| --- | --- | --- | --- |
| 全部 on | `ON` | 0.8096 mW | 0.7291 mW |
| 全部 off | `OFF` | 0.8096 mW | 4.7e-13 W |
| 条纹 | `ON` | 0.4048 mW | 0.3535 mW |
| 条纹 | `OFF` | 0.4048 mW | 0.0850 mW |

全部 off 时，光线追迹的 off 光束指向 `OFF`，但最强的晶格级次 (−3, 3) 偏离它 3.1°，落在平面之外：这个上界
不是下界。光线追迹没有光束到达的地方，衍射分析只找到晶格旁瓣，低于光的 1e-6。在 Project 中 `ON` 和 `OFF`
位于 100 mm 处，那里是光束的近场，收集计算为 `OUT_OF_MODEL_SCOPE`。

## 结果

| 目标 | 数值 | 界限 | 评估 |
| --- | --- | --- | --- |
| `on_direction_u`、`on_direction_v` | 0 | ± 1e-6 | MET |
| `off_direction_u`、`off_direction_v` | 0 | ± 1e-6 | MET |

目标只有方向。平面上的功率目标无法判定：光线追迹只从上方给出每束光的功率界，并让未送出的光没有声明去向，
因此即使只设上限也会保持 INDETERMINATE。功率由衍射分析给出（见上文）。去掉反射率后，方向目标仍为 MET。

用 os-optics 0.16.0 验证（无 catalog）；执行状态 COMPLETED。模型是像素化器件的标量 Fraunhofer 衍射，
每个微镜是一个平的倾斜小面：不含小面孔径以外的镜缘衍射，不含偏振依赖。图案保存整数，因此其 SHA-256
在各平台上相同。平面位姿由 `math.sin` / `math.cos` 算出并取整（位置取到 1e-9 mm，四元数取 12 位小数）；
由于这些函数的末位可能因平台而异，重建检查按 1e-9 以内比较数值。
