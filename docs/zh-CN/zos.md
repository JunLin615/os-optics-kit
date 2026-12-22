# 读取与重放 OpticStudio 测量

[外部工具](interop.md) · [English](../en/zos.md) · 简体中文

`os-optics-kit zos` 可以离线复核本地归档，无需安装引擎、商业软件或许可证。仅 `probe` 和 `run` 启动作业进程。
所有命令都拒绝覆盖已有输出。复核完成后，仍应根据每项测量的状态和数值判断是否满足设计要求。

## 分波长照度示例

在空目录运行以下代码即可生成一组模拟数据。实际复核时，应从导出记录取得两个摘要，核对原文件字节。

```python
from hashlib import sha256
from pathlib import Path
import json

csv = b"field,angle,chief_y,sampling,470,540,620\n1,0,0,80,1,1,1\n2,18,2,80,.55,.60,.65\n"
Path("fields.csv").write_bytes(csv)
setup = dict(prescription_sha256=sha256(b"synthetic lens").hexdigest(), version="example",
             distance_mm="inf", focus_mm=0)
source = dict(**setup, path="fields.csv", sha256=sha256(csv).hexdigest())
spec = dict(sources=[source], waves=[[470, 1], [540, 2], [620, 1]], chief_wave_index=2,
            sampling_requested=80, heights_mm=[0, 2], threshold=.5)
Path("spectral.json").write_text(json.dumps(spec), encoding="utf-8")
```

```sh
os-optics-kit zos reli spectral.json --out readings.json
```

主波长与加权结果均在 2 mm 处最低，数值均为 0.60。报告保留每行的物方角（度）、主光线像高（mm）、
采样请求值和可选的回读值 `sampling_actual`。列名也支持 `samp` 和 `chief540`（数字换为实际主波长）。
若指定 `target_mm`，目标与实测像高相差超过 0.00001 mm 时标出映射异常。若带有 `weighted` 和 `zero` 列，
程序会复核加权值与零值数量。`axisEFNO` 行单独处理，不计入照度。

`waves` 按原波长序号依次列出 [波长 nm, 正权重]，序号从 1 起算。在每个场点按权重计算相对照度平均值，
再求片内抽样最低值。每个通道在首末两个指定有符号像高之间独立判读，不能据此断定两点之间都满足阈值。
名义最低值和最大回升仅使用指定的请求档位。其他档位用于发现同一像高和角度上的过线翻转。
各档数值相同仍不足以证明收敛。

`summary.review_channels` 列出需要复核的波长或加权通道。即使加权值恰好不变，单个波长随采样档位跨过门槛时，
整份复核也会标为 `UNKNOWN`。读数明确低于门槛时，复核仍可完成。`sampling_changes` 统计请求与回读不同的行数，
仅凭两者不同无法断定测量出错。

来源或数据行中声明的 `Wave=0` 以及旧列 `RELI`、`ri120` 仅保留原始记录，不为其指定波长。
显式读数若重复声明光谱、主波长序号、处方摘要、版本、`distance_mm` 或 `focus_mm`，须与采集记录一致。
相邻零值只表示采样点上连续报零。
出现零值时仍显示加权算术结果并提示复核。实物辐照度需要另做独立的辐射度学分析。

轴上 EFNO 可用 `os_optics_kit.zos.read_efno(path, version=..., prescription_sha256=..., wave_index=...,
field_index=..., wavelength_nm=...)` 读取。CSV 包含 `rx,mm,focus` 和 `EFNO40`、`EFNO80` 等列，
可用 `EFNO80_actual` 保存回读档位。每项保留请求值和来源摘要。重复读数冲突时报错。
未指定波长时用 `wave_index=0, wavelength_nm=None`。

## 直接 FFT 与 MTF 随视场变化的插值曲线

每个报告路径相对于输入 JSON。每份原文都要附上采集时的处方摘要、软件版本、物距和有符号焦令，
程序检查这些条件及光谱是否一致。它们来自采集记录，仅看原文无法证明处方和焦位。

下面的例子沿用上一段 Python 变量，在同一有限物距生成两份微型报告。直接 FFT 的方向顺序是 S、T，
视场曲线的方向顺序是 T、S。

```python
setup.update(distance_mm=50, waves=[[540, 1]], chief_wave_index=1, grid=128)
fields = [dict(object_y_mm=y, chief_y_mm=h) for y, h in [(0, 0), (-5, -1), (-10, -1.8)]]

def report(path, body, rows, **more):
    raw = body.encode("utf-8")
    Path(path).write_bytes(raw)
    return dict(**setup, path=path, sha256=sha256(raw).hexdigest(), fields=fields, rows=rows, **more)

fft = "".join(f"Field: {y} mm\nSpatial Frequency Sagittal Tangential\n0 1 1\n50 {s} {t}\n"
              for y, s, t in [(0, .9, .9), (-5, .5, .7), (-10, .6, .8)])
scan = "Spatial Frequency: 50 cycles/mm\nRelative Field Tangential Sagittal\n0 .9 .9\n.5 .68 .48\n1 .8 .6\n"
pair = dict(direct=[report("fft.txt", fft, 2)], versus_field=[report("field.txt", scan, 3, density=3)],
            frequencies_cyc_per_mm=[50])
Path("reports.json").write_text(json.dumps(pair), encoding="utf-8")
```

```sh
os-optics-kit zos mtf reports.json --out paired.json
```

弧矢方向插值谷值为 0.48，对应直接复测为 0.50。`rows` 是每条曲线预计导出的行数，须独立于 FFT 网格与扫描密度声明。
支持 UTF-8 或带 BOM 的 UTF-16 中文、英文表格。每段直接 FFT 要用有符号的视场标题，有限距为 mm，
无穷远为度。有限距物方角采用 `atan2(-object_y_mm, distance_mm)`。相对视场从 0 扫到 1，
按指定子午面末端的物方坐标换算位置。谷值落在两次主光线读数之间时不推算实际像高。
`recheck_tolerance` 默认为物方坐标 0.000001 mm 或度。复测结果保留坐标差、方向、网格和警告。
扫描范围以外的直接测点另存，不参与片内最低值。缺少指定频率、表格不全或身份冲突时拒绝拼接。

两份报告都使用周期/mm。扫描报告的每个频率标题必须标明单位。直接 FFT 可单独标注单位或在列名中注明。
旧版直接 FFT 省略单位时仍可读取，此时请核对原始导出设置。报告中以 µm 或 nm 标出的波长、
最大视场所标的单位须与声明的工况一致。

可选的 `engine_lines` 条目使用同样的工况、光谱和主波长序号，并提供已存成像分析的 `path` 和 `sha256`、
引擎的 `run_identity`（含 `engine_input_hash` 和 `result_hash`）、`line_id` 及与直接测点相符的一个 `field`。
只支持同一单波长。程序核对两个引擎摘要，在实际采样频率上按方向读数，保留引擎状态。
含警告、执行不全、未知或未收敛的结果不计算差值。MTF 应为无量纲数值，读数所标的观测面应与成像监视面一致。

## 复核本地筛选代理

`os-optics-kit zos proxy screening.json --out errors.json` 只评估用户提供的相对数值。工具包不分发插件、
模型或校准数据。请在本地记录测量数据的出处和使用许可。
输入需提供 `source`、`proxy_version`、外部软件 `version`、`waves`、`sampling_requested`、`threshold` 和
以小数表示的正安全余量 `guard`。`calibration`、`holdout`、`queries` 三组的处方摘要不能交叉。
每行包含 `prescription_sha256`、`version`、`sampling_requested`、`angle_deg`、布尔值 `zero_band`
和依波长排序的 `predicted` 数组。校准和留出两组还要提供显式原生读数 `measured`，且各项均为正。

有符号误差以百分点表示，等于（预测值 − 实测值）× 100。复核余量取用户指定值和校准最大绝对误差中的较大者。
留出误差超过该余量时，必须显式复测。缺色、非正值、零带存在或未知、工况变化、任一波长或加权值接近门槛，
以及角度或通道预测值超出校准范围时也要求显式复测。校准范围不能证明新镜头可靠，`SCREEN_ONLY` 仅供初筛。

## 可选的独立作业

### Windows 单波长 RELI 测量

本例适用于有授权、允许用 .NET Framework 直接加载 `ZOSAPI_Interfaces.dll` 和 `ZOSAPI.dll` 的 Windows 安装。
两份程序集必须位于用户指定的同一可信目录。将源码中的[独立适配器](../examples/zos/standalone_reli.py)
和自己的顺序模型 `lens.zmx` 放在本地私有工作目录中。
示例使用 [Python.NET](https://pythonnet.github.io/pythonnet/python.html) 的 `netfx` 运行时，
请使用兼容的 64 位 CPython 环境，确保同一解释器能导入 Kit 和
[pythonnet 3.2.1](https://pypi.org/project/pythonnet/3.2.1/)。先核实所用商业软件支持这一组合。
仓库不附带商业程序集，示例不会安装依赖、搜索注册表或下载文件。

在该工作目录打开 PowerShell。执行前，请将以下波长和视场改为模型中的实际值。序号从 1 起算。
示例选用第 2 波长 550 nm、第 3 角视场 (0°, 15°)。JSON 中序号和采样请求使用整数，波长和角度使用小数。

```powershell
$env:OS_OPTICS_ZOS_DIR = (Resolve-Path -LiteralPath (Read-Host 'Trusted OpticStudio directory')).Path
os-optics-kit zos probe --bridge standalone_reli.py --out build-check --timeout-s 120
if ($LASTEXITCODE -ne 0) { throw 'Inspect build-check before continuing' }
$build = (Get-Content -LiteralPath build-check/probe.json -Raw | ConvertFrom-Json).version
$job = @"
{
  "code": "one-wave",
  "model": "lens.zmx",
  "version": "$build",
  "settings": {
    "wave_index": 2,
    "wavelength_nm": 550.0,
    "field_index": 3,
    "field_xy_deg": [0.0, 15.0],
    "sampling_requested": 60
  }
}
"@
New-Item -ItemType File -Path one-wave.json -Value $job -ErrorAction Stop | Out-Null
os-optics-kit zos run one-wave.json --bridge standalone_reli.py --out first --wait-s 120 --timeout-s 300
```

`probe` 新建独立实例，将模式 `mode`、授权 `licensed` 和实际版本号记录在 `build-check/probe.json`，
随后关闭实例，全程不打开模型。`run` 再次核验这些条件，只载入作业目录内的模型副本，
并检查载入返回值、当前文件和系统状态。适配器读回有效波长和视场序号，将波长从 µm 换算成 nm，
读回两个方向的视场角（度）。若与请求不符，跳过操作数计算，实际设置留在 `first/readback.json`。
一致时仅调用一次 `GetOperandValue`，明确传入 RELI 的波长序号、场序号及采样请求。
`values.RELI` 是以小数表示的相对照度。该操作数没有返回实际采样值，`sampling_actual` 留空。
报零需要另行核查。适配器不保存模型、不修改评价函数，作业进程在 `finally` 中调用 `CloseApplication()` 关闭独立实例。

### Windows 上的 .NET Framework 示例

如果已安装 64 位 .NET Framework 编译器，请把 [standalone_reli.cs](../examples/zos/standalone_reli.cs)
和自己的文本 ZMX 复制到新的私有目录。该示例直接使用本机 API 程序集，已在一台授权版本读回值为
`190513` 的 Windows 设备上实测。上面的 Python 示例取决于本机 Python.NET 与 API 的兼容性。
进程即使返回零，只要缺少所需的探测或测量记录，作业仍会失败。

```powershell
$env:OS_OPTICS_ZOS_DIR = (Resolve-Path -LiteralPath (Read-Host 'Trusted OpticStudio directory')).Path
$zos = $env:OS_OPTICS_ZOS_DIR
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (Test-Path .\StandaloneReli.exe) { throw 'Use a fresh directory' }
& $csc /nologo /warnaserror+ /platform:x64 "/r:$zos\ZOSAPI.dll" "/r:$zos\ZOSAPI_Interfaces.dll" `
    /r:System.Web.Extensions.dll /out:StandaloneReli.exe standalone_reli.cs
if ($LASTEXITCODE -ne 0) { throw 'Check the local SDK and assembly paths' }
os-optics-kit zos probe --bridge .\StandaloneReli.exe --out native-check --timeout-s 120
if ($LASTEXITCODE -ne 0) { throw 'Inspect native-check before continuing' }
$build = (Get-Content -LiteralPath native-check/probe.json -Raw | ConvertFrom-Json).version
```

沿用上文 `$job` 代码块，将刚读回的构建号、模型文件名、波长及角视场写入 `one-wave.json`。
测量和重放应使用同一可执行文件。

```powershell
os-optics-kit zos run one-wave.json --bridge .\StandaloneReli.exe --out native-first --timeout-s 300
```

示例适用于单配置顺序模式的文本 `.zmx` 文件，要求使用角视场并包含 `FTYP` 和对应序号的 `WAVM`。
必要时先单独导出副本。程序以 µm 读取波长，换算到 nm 后比对。实测环境中，请求越界序号可能返回最后一条波长，
因此先按处方有效行数检查序号，再用 `WLEN` 的第二个整数参数指定波长，核对当前模型中的实际值。
程序还会核对所选角视场的两个坐标，再调用 `RELI`。回执记录请求采样值，实际采样保持未知。
完成只说明在所列条件下读到了原生操作数。相对照度的独立物理积分需另做验证。

只选择自行编译或已审查的可执行文件。Kit 将它复制为私有作业目录中的 `adapter.exe`，唯一的命令行参数是
`request.json` 的 SHA-256。自定义进程应核验输入，新开并关闭独立实例，返回与 Python 进程相同的探测及读回记录。
作业目录只用来暂存输入输出，程序具有当前账户的权限。另行管理所用依赖和材料库版本，勿分发本机二进制文件、处方及进程日志。

### 失败留档和重试

重试前先检查 `worker.log`、`probe.json` 和已有的 `readback.json`。若探测在建立连接前失败，
只能从日志和作业回执查找原因。输入保持一致时可在同一目录执行下行命令。更改模型、适配器、设置或版本后需新建作业。

```sh
os-optics-kit zos run one-wave.json --bridge standalone_reli.py --out retry --replay first/one-wave.run.json
```

请仅使用可信的 Python 适配器。其子进程以当前账户权限和 `-I` 模式运行，所有输出请保留在本地。
自定义适配器需提供 `connection()` 与 `measure(system, settings)`。作业进程调用该连接的 `CreateNewApplication()`。
测量函数返回 JSON 对象，包含从系统读回的 `settings` 和非空的 `values`。Python 作业进程会在测量前后核对当前模型文件。
`values.RELI` 必须是非负的 JSON 数值。若提供 `unit` 和 `zero_reported`，单位须为 `"1"`，零值标记须与读数相符。
只有单位或采样信息时视为缺少读数。工具不会执行归档文件指定的代码。

只用独立连接，工具不接管用户窗口。同一账户下的工具进程共用文件锁串行执行。其他账户、独立客户端和
已脱离进程树的应用不在锁的控制范围内。超时时仅终止该作业的进程树。重试前请核实有无脱离的应用进程。
请求摘要涵盖作业编号、模型和适配器字节、期望版本及设置。外部目录库和已安装的模块需另行锁定版本。
重放时保持输入一致，指定最近一次记录，并选用新目录。每次尝试分别保留日志、已有的探测及回读文件，
`CODE.run.json` 记录排队时长、作业时长、退出码、请求摘要和尝试序号。即便进程退出码为零，回读设置不符也记作失败。

退出码 0 表示完成，2 表示需要复核，4 表示拒绝请求或作业失败，130 表示中断。
