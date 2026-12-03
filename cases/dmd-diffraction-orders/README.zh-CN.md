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
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40
python check_orders.py check --out checks
```

## 检查结果

`check_orders.py` 把引擎结果与一个独立的平面波阵列因子 × 倾斜微镜包络（边长为 间距·√填充因子 的
方形微镜）对比，归一化为传播级次合计等于填充因子。

| 检查 | 引擎 | 参考 | 结论 |
| --- | --- | --- | --- |
| 全部 on：方向 | 沿法线 | 反射定律 | 在 1e-13° 以内 |
| 全部 on：功率 | 0.8096 mW | 1 mW × 0.92 × 0.88 | 一致 |
| 全部 off：方向 | 偏离法线 48.000° | 反射定律 | 在 1e-13° 以内 |
| 最强级次 (32, −4) | 0.24998 | 0.25002 | 在 1 % 以内（此处 0.02 %） |
| 次强级次 (33, −4) | 0.10860 | 0.10862 | 在 1 % 以内 |
| 最强十个级次的方向 | 光栅方程 | — | 在 1e-9 以内 |
| 120 mm 处 0.3 mm 孔径对准 (32, −4) | 0.24998 | 该级次功率 | 在 0.1 % 以内 |
| 孔径移到通往 (33, −4) 的中点 | 3.1e-7 | 级次之间 | 低于该级次的 0.1 % |
| 孔径对准 (33, −4) | 0.10860 | 该级次功率 | 在 0.1 % 以内 |
| 收集光路中放一个吸收平面 | 被拒绝 | — | `MODULATOR_FIELD_COLLECTION_OBSTRUCTED` |
| 去掉反射率（`set_value` 设为 null） | 相对功率不变；列出级次 ≤ 0.8826 mW，有界 | 0.7766 mW / 0.88 | `REFLECTANCE_NOT_STATED` |
| 重跑 `run/project.json` | 哈希相同 | — | 一致 |
| 切换到合成产品 `OS-OPT-TEST-DMD-1920X1080-7P56UM` | 级次与功率账目相同 | — | 来源记录指向该产品 |

级次行中的功率相对于入射到阵列上的功率。

## 结果

| 目标 | 数值 | 界限 | 评估 |
| --- | --- | --- | --- |
| `on_power` | 0.4048 mW | ≥ 0.4008 mW | MET |
| `off_power` | 0.4048 mW | ≥ 0.4008 mW | MET |
| `on_direction_u` | 0 | ± 1e-6 | MET |
| `off_direction_u` | 0 | ± 1e-6 | MET |

落在微镜之间或被微镜吸收的光在模型中没有声明去向，所以平面上的功率是一个下界：只设下限的目标可以判定，
带上限的目标会保持 INDETERMINATE。去掉反射率后，两个功率目标变为 INDETERMINATE，方向目标仍为 MET。

用 os-optics 0.15.0 验证（无 catalog）；执行状态 COMPLETED。模型是像素化器件的标量 Fraunhofer 衍射，
每个微镜是一个平的倾斜小面：不含小面孔径以外的镜缘衍射，不含偏振依赖。图案保存整数，因此其 SHA-256
在各平台上相同。
