# 核对处方导入结果

[os-optics-kit](../../README.zh-CN.md) · [English](../en/prescription-import.md) · 简体中文

`import-prescription` 可读取 .zmx、.seq 和 .len 文件。不加选项时沿用已安装引擎的默认读取方式。
批量处理只扫描这三种后缀。单文件导入可保留标准输出，目录导入可保留 `import-report.json` 作为核查记录。

```sh
os-optics-kit import-prescription objective.zmx --audit --unknown-glass refuse
os-optics-kit import-prescription lenses --out projects --agf-map materials.json
```

加 `--audit` 后，单文件的成功响应和目录报告中各条导入成功记录都会包含下列信息。
指定材料策略、AGF 映射、完整机械边缘或案例焦位时也自动提供这些信息。

| `audit` 下的字段 | 含义 |
| --- | --- |
| `reader` | 引擎的读取报告，含来源摘要、材料选择、按面序排列的元件和带位置的告警。读取器未提供报告时为 null。 |
| `project_hash` | 整份工程的哈希，包括非光学修改。 |
| `identities` | 每个配置对应一条记录。单状态的 `configuration_id` 为 null。引擎给出的 `prescription_hash` 对应选定的光学状态，包括材料色散。缺少接口或无法表示该状态时哈希为 null，可查看 `problems`。 |

哈希适合核对精确身份。发生舍入或参考系变化时，应比较原始物理量来判断数值一致性。
原生工程合法也可能无法完整导出成顺序处方。

## 材料选择和机械边缘

`--catalog FILE` 指定公开目录。未知材料策略可选 `refuse`（拒绝）、`substitute`（允许替代）
或 `substitute_any_maker`（允许跨厂商替代）。检查 `reader.glasses` 中的原名、选定 ID 和替代信息。
如果读取器支持文件内嵌的材料定义，则优先使用该定义。

使用本地 AGF 时，请将下例的摘要改为可信源文件的完整 SHA-256，并在文件所在目录保存 `materials.json`。
`sources` 中的键是目录标签。源文件路径限于映射文件所在目录及其子目录。旧编码请在对应源记录中指定
`encoding`，`manufacturer` 可省略。请按实际目录更换版本、ID 和牌号。

```json
{
  "catalog_version": "2025-01-01.1",
  "sources": {
    "LAB": {"path": "local.agf", "sha256": "<trusted SHA-256 of the file>", "manufacturer": "Lab"}
  },
  "materials": {"GLASS-A": "LAB:DEMO"},
  "substitutions": {"OLD-GRADE": "GLASS-A"}
}
```

`--agf-map` 只选择指定记录。省略 `substitutions` 即不允许替代。
它不能与 `--catalog` 或自动替代策略同时使用。摘要、选材或解码有误时，命令会在清理输出目录前拒绝该材料库。
私有材料库应留在本地，生成的工程也含材料信息。

若面形有独立的终止半径，请核对 `reader.members[].profiled_edges`。清孔半径控制通光。
声明的机械外缘可能超出原生玻璃轮廓，`MECHANICAL_RIM_NOT_MODELLED` 会标出差异。
可用 `--require-full-rims` 拒绝有差异的导入。用于机械设计前还需单独检查追迹结果和装配间隙。

## 五色相机案例

可选的 `--rx-focus` 适配器按本例的约定读取一份 JSON 文件，将数据交给引擎现有顺序处方接口，生成原生工程。
将以下合成样例保存为 `rx.json`。

```json
{
  "units": "mm", "half_angle": 5, "image_z": 17.5,
  "focus": {"inf": 0, "100": 0.16, "1000": 0.018, "2000": 0.008, "5000": 0.003},
  "surfaces": [
    {"id":"front", "type":"lens", "z":0, "c":0.05, "k":-0.4, "a":[1e-6,0,0,0,0,0,0,-1e-24], "sd":3, "profile_end":3.1, "edge":3.4, "mat":"DEMO", "n":[1.53,1.52,1.51,1.5,1.49]},
    {"id":"rear", "type":"lens", "z":2, "c":-0.05, "k":0, "a":[], "sd":3, "mat":"AIR", "n":[1,1,1,1,1]},
    {"id":"iris", "type":"stop", "z":5, "c":0, "k":0, "a":[], "sd":1, "mat":"AIR", "n":[1,1,1,1,1]},
    {"id":"window", "type":"cover", "z":13, "c":0, "k":0, "a":[], "sd":3, "mat":"DEMO", "n":[1.53,1.52,1.51,1.5,1.49]},
    {"id":"exit", "type":"cover", "z":13.4, "c":0, "k":0, "a":[], "sd":3, "mat":"AIR", "n":[1,1,1,1,1]}
  ]
}
```

```sh
os-optics-kit import-prescription rx.json --rx-focus inf --out far.json
os-optics-kit import-prescription rx.json --rx-focus 100 --out near.json
os-optics project check near.json
os-optics project pupil near.json --source SRC1 --wavelength-nm 546 --sample 0 0 --sample 0 0.5
```

- 表面沿 +Z 方向排列，独立镜片各有两个面，另有一道平面光阑，最后两个面是平行盖片。
  `z` 为顶点绝对位置，单位 mm。第一个顶点成为工程原点。`c` 为有符号曲率，单位 1/mm。
  `k` 为圆锥系数，`a` 是从 A4 起的偶次矢高系数，单位为 mm 的一减阶次方。
  示例首面的最后一个非零项为 A18。`sd`、`profile_end` 和 `edge` 均为半径，单位 mm。
- `mat` 和 `n` 描述该面之后的介质。五个样本依次对应 436、486、546、587、656 nm，
  权重依次为 1、2、3、2、1，主波长为 546 nm。按 20 °C、0 Pa、周围折射率为 1、体吸收为零的数值约定，
  直接使用表内折射率，不查询外部目录。
- `image_z` 和各顶点取无穷远位置。焦表的键为 `inf` 或从首顶点量起的正物距，单位 mm。
  命令按键精确读取，不插值。盖片与像面同步移动。100 mm 时光阑后的间隔变为 8.16 mm，
  盖片厚度仍为 0.4 mm，盖片到像面的距离仍为 4.1 mm。
- 探针取轴上和 `half_angle`（度）两个视场。有限物距 D 时后者的物高为 −D tan(half_angle)。
  可检查 `project pupil` 的观察面记录确认光线到达。近轴瞄准的宽视场光线可能偏离实体光阑，
  归一化入瞳坐标与光阑上的相对高度也可能不同。

写出前，适配器从工程数据重新提取面表，核对位置、间隔、光阑、清孔和面形半径、曲率、偶次项、
介质、五色样本、探针视场及环境。发现不一致时拒绝写出。`audit.reader.case` 保留完整焦表、当前选择、
原始坐标原点、视场定义、回读诊断和工程未表达的元数据字段名。每次仅写出所选工况，其余焦位保留在报告中。

## 引擎支持

可选能力分别使用 [OS Optics](https://github.com/JunLin615/os-optics) 的 `read_agf_catalog`、
`project_from_prescription`、`require_full_rims` 和 `prescription_identity`。请求的导入选项不可用时返回
`ENGINE_UNSUPPORTED`。使用配套源码时，请在 Kit 所在环境安装引擎并核对 Kit 支持的版本范围。

```sh
python -m pip install "os-optics @ git+https://github.com/JunLin615/os-optics.git@main"
```
