# 镜头起点与一阶量恢复

[English](../en/lens-starts.md)

`os-optics-kit architecture` 每次处理一个起点。它能按光焦度构建镜组，也能从原生 Project
出发改变结构、恢复一阶量，再用引擎追迹。原件保持不变，其他 Kit 命令沿用原有行为。

## 从组光焦度开始

将下例保存为 `start.json`。它把一片厚透镜拆成两片，中间留空气间隔，然后调整首面半径。
可选用独立设计树分支记录本次尝试。

```json
{"wavelength_nm":550,"waist_radius_mm":0.8,"image_distance_mm":48,
 "groups":[{"power_per_mm":0.02,"diameter_mm":12,"center_thickness_mm":4,
            "material":{"constant_index":1.5,"valid_band_nm":[400,700]}}],
 "mutations":[{"op":"split","model_id":"G1","new_id":"G1B","gap_mm":0.5,"fraction":0.5}],
 "recovery":{"max_evaluations":25,"efl_mm":{"goal":45,"tolerance":0.001},
             "radii":[{"model_id":"G1","surface_id":"S1","bounds_mm":[20,90]}]}}
```

```sh
os-optics-kit architecture start.json --out start --branch split
```

首组从 x = 0 起始。1 mW 高斯光束的束腰在 x = −5 mm 处，沿 +X 传播，环境气压设为零。
`waist_radius_mm` 为光强降至 1/e² 处的半径。观测面 `image` 的半径为 12.5 mm，
位于末组出射顶点后 `image_distance_mm` 处。从第二组开始，每组给出正值 `gap_mm`，
表示前组出射顶点到本组入射顶点的间距。组件和模型按顺序编号为 G1、G2 等，光阑也占一个编号。

每个有光焦度的组使用非零有符号 `power_per_mm`（单位 mm⁻¹）和原生 `lens.singlet`
参数，包括 `diameter_mm`、`material`，也可以用 `shape_factor` 改变弯曲。带
`opening_diameter_mm` 的组使用原生圆孔光阑 `aperture.circular`。引擎按材料及环境
约定计算半径，随后重新测量实际厚透镜系统的光焦度。示例没有声明材料体吸收率，
光线可以到达，但功率仍可为未知。

## 从供体处方继续

将下例保存为与 `start` 目录同级的 `continue.json`。父节点应包含同一 Project。
每次运行请用新目录和新分支名。

```json
{"project":"start/trial/project.json","components":["G1","G1B"],"source_id":"SRC",
 "wavelength_nm":550,"plane":"image",
 "mutations":[{"op":"bend","model_id":"G1","delta_curvature_per_mm":0.001}]}
```

```sh
os-optics-kit architecture continue.json --out next --parent split --branch bent
```

供体可以是 Project 对象或相对于输入文件的路径。按传播顺序列出组件 ID，指定光源、
波长（nm）和观测面 ID。Project 含配置时用 `configuration` 选择一个状态。
使用自包含的原生模型。被修改模型在选中光路上应仅出现一次，可以作为独立组件或
COMPOUND 的直接成员。

使用 Lens 时先核对引文、实施例定位、署名、再分发条款、声明文件以及缺失信息。
提供原始处方文件，用 `lens` 传入完整的 `os_optics_lens.reuse.inspect_donor`
响应或其 JSON 文件路径，用 `reuse_review` 说明本次复用依据。Kit 将原件按 LF
换行计算 SHA-256，核对摘要、配置和原件中的每个面间介质。有材料指纹或目录版次时也会核对。
报告中的 `material_validation` 应保持为 `NOT_PERFORMED`。出版物缺少定位信息、记录缺少
许可关联或处方没有面间介质时，`unconfirmed` 应列出相应的缺项。自建设计可省略定位信息。

Kit 在 `origin.lens` 中保留调用方提供的原始报告。Kit 未独立核实引文和条款，
`origin.lens_source_verification` 为 `UNVERIFIED`。复用许可和声明要求仍由使用者核查。
详见 [Lens 供体核查](https://github.com/JunLin615/os-optics-lens/blob/main/docs/DONOR_REVIEW.md)。
直接使用普通 Project 无需安装 Lens。

## 按顺序执行变异

| 操作 | 输入和效果 |
| --- | --- |
| `substitute` | 换材操作放在最前。给定 `model_id`、相邻局部面号 `from_surface_id` 和 `to_surface_id`，以及新 `material_id`。可用已声明材料，也可在 `materials` 下添加 ID 不同的完整 Project 材料记录。 |
| `split` | 指定单片 `model_id`、未占用的 `new_id`、大于零且小于原中心厚度的 `gap_mm`，以及严格介于 0 和 1 的 `fraction`。第一片按此比例分取剩余厚度和薄透镜光焦度。 |
| `bend` | 两面曲率同时增加 `delta_curvature_per_mm`，保持曲率差。平面曲率为零。 |
| `spherize` | 将 `model_id`、`surface_id` 对应面的圆锥常数和偶次项按 `fraction` 比例移除，取值 (0, 1]。可从保存的子代再分步延续。 |

拆片保留原外顶点、外面形和外镀膜。新增两个内面均不镀膜，曲率在原两面之间插值且
彼此相等，通光半径取原两面较小值。面号只在各模型内有效，原后表面随第二片进入新模型。
须另行检查间隙和制造可行性。

组合单元的成员因变异而超出该单元的 `DERIVED` 包络时，包络随之扩大，与 `edit` 相同。其他状态的包络是边界，
变异会被拒绝（`MEMBER_OUTSIDE_ENVELOPE`）。

`materials.json` 仅记录换材提案，位于配置展开、几何变更和恢复之前。可将文件字节交给
Lens 的 `audit_material_substitution`。若替换被拒绝，使用流程记录的失败原因。
引擎在展开配置时拒绝换材提案，`architecture.json` 会在 `materials` 阶段记录
`REFUSED`，保留原审查报告和引擎返回的问题，不再执行恢复和追迹。
换材提案可能仍含旧派生值，也可能未通过校验。经过试算的状态见 `trial/project.json`。
`origin.json` 保留原材料定义及版本。程序不会按相似度自动换材。

## 读取结果

恢复阶段调用现有 [优化器](studies.md)，只以有效焦距 EFL 和后焦距 BFL 中的一项或两项为目标。
两者均以 mm 计，后焦从所列最后组件的出射顶点起算。每个目标的正绝对容差同时用作残差尺度。
`radii` 每行指定模型、局部面号及有限半径的 `bounds_mm`，上下限递增且同号。
`max_evaluations` 限制求解器评估次数，包括差分探测。独立会话复算和最终完整追迹单列。
对照分支应保持相同预算、光源、波长、目标和追迹条件，比较时一并列出实际投入。

`architecture.json` 记录来源、一阶状态、引擎身份、复核、追迹和退出原因。
`edits.json` 记录几何变更，`recovery/` 保存优化输入、历史、计数和终止依据，
`trial/run/` 保存实际追迹。使用 `--branch` 时，Kit 将试验和证据归档到设计树并写出
`commit.json`。指定 `--parent` 就使用该节点，否则有变更时从原处方节点派生，
无变更时直接作为根节点。`--workspace` 选择工作区。拒绝的变更保留输入和原因。

- 退出码 0 表示 TRACED 或 RECOVERED。两者均要求引擎在模型适用范围内完成运行，
  指定光源、波长下至少有一条瞳面光线沿完整直接路径到达指定观测面。RECOVERED 还要求
  复算一致且所有一阶目标在容差内。单凭求解器停止不能判定恢复。失光、光斑、功率和原始
  目标需分开看，目标未通过的记录仍然保留。
- 退出码 1 表示优化无可行候选，2 表示恢复或复核未完成，3 表示执行不完整或超出模型范围，
  4 表示无效或被拒绝的输入，Ctrl-C 返回 130。
- 结构签名按顺序记录各组模型类别、介质区间数及指定波长的光焦度正负。文件名、模型 ID 与
  未改变光焦度符号的小幅弯曲不会改变签名。不同来源可能有同一签名，独立起点数应追溯
  来源和父子关系，不能按输出文件数计算。
