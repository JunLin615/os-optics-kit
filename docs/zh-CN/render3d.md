# 用 OS Render 检查镜头和装配

[os-optics-kit](../../README.zh-CN.md) · [English](../en/render3d.md) · 简体中文

用 `render3d` 查看光线进入挡光环的位置，在同一视角检查扩孔效果，或为玻璃镜组布光并生成产品图。
该命令在独立的本地进程中运行 [OS Render](https://github.com/JunLin615/os-render)。
原有的[查看器](viewer.md)、浏览器制图和光学计算均可独立使用。

**导出前须获得许可。** 请求中包含真实的设计网格，也可能含有 CAD、光路和对比数据。请将数据留在本地，
只使用可信的输入和可执行文件，在运行目录外新建输出目录，仅在所有输入均获准导出时传入
`--allow-export`。受限预览仍受限制。修改后请重新执行相应的光线追迹或机械检查，避免混用不同版本的观察包与报告。

## 从源码安装

从当前 [Engine](https://github.com/JunLin615/os-optics)、
[Kit](https://github.com/JunLin615/os-optics-kit) 和 OS Render 源码目录的共同上级目录开始。
若已有工具，将 `renderer` 设为本地可执行文件路径，并将 Engine 和 Kit 加入当前终端的 PATH。
也可指定渲染环境的 Python 可执行文件。只做 CPU 工程检查时可以省略 `[studio]`。

Linux

```sh
python3.12 -m venv .opt
python3.12 -m venv .render
.opt/bin/python -m pip install ./os-optics ./os-optics-kit
.render/bin/python -m pip install "./os-render[studio]"
export PATH="$PWD/.opt/bin:$PATH"
renderer=.render/bin/os-render
"$renderer" doctor --device cpu
```

Windows x64 · PowerShell

```powershell
py -3.12 -m venv .opt
py -3.12 -m venv .render
.\.opt\Scripts\python.exe -m pip install ./os-optics ./os-optics-kit
.\.render\Scripts\python.exe -m pip install "./os-render[studio]"
$env:Path = "$(Resolve-Path .\.opt\Scripts);$env:Path"
$renderer = '.\.render\Scripts\os-render.exe'
& $renderer doctor --device cpu
```

## 检查五片式非球面镜头

以下命令在两种终端中均可逐行运行。[案例](../../cases/aspheric-lens/README.zh-CN.md)的追迹完成后退出码为 1，
因为 25° 视场的三项光斑指标未达标。请保留这一结果。

```sh
os-optics project run os-optics-kit/cases/aspheric-lens/project.json --out-dir lens-run
os-optics-kit render3d lens-run --out lens-section --allow-export --renderer "$renderer" --style section --rays viewer --size 960x540
os-optics-kit render3d lens-run --out lens-still --allow-export --renderer "$renderer" --style product --device cpu --spp 64 --size 960x540
```

打开 `lens-section/overlay.png` 和 `lens-still/product.png`。从九个视场与波长组合的光源出发，
沿光路查看五片透镜。光阑与观察面在此视角仅呈侧边，切换到默认工程视图可查看其形状。
在 `objects.json` 中找到四个非球面（S1、S3、S9、S10 依次对应 `L1-S1`、`L2-S1`、`L5-S1`、`L5-S2`）。
若需精确处方轮廓，请使用 `os-optics view lens-run --no-browser --snapshot profiles --section ALL`。
渲染剖视图会裁切整个场景的三角网格，切面不封口。

提高采样数可减少产品图噪点。复用相机并仅显示组合镜头，便可在工程图中检查相同视角下的轮廓。
工程图选取沿相机直线进行，即使 Studio 在该处显示反射像也是如此。

```sh
os-optics-kit render3d lens-run --out glass --allow-export --renderer "$renderer" --style product --size 1080x608 --spp 160
os-optics-kit render3d lens-run --out registered --allow-export --renderer "$renderer" --camera-from glass --only AS --rays none
```

## 对比两种挡光环

按[光机示例](mechanical.md)使用独立的 OS Mech 环境生成 `demo`、`narrow` 和 `open`。
保留已有的 `.opt` 环境。两次检查均加上 `--view --allow-export` 以保留各自的观察包。小孔径检查预期退出码为 1。

```sh
os-optics-kit render3d demo/run --mechanical narrow --out first --allow-export --renderer "$renderer" --style section --rays checked --path 'beam#0/96'
os-optics-kit render3d demo/run --mechanical open --out second --allow-export --renderer "$renderer" --style section --rays checked --path 'beam#0/96' --compare first
os-optics-kit render3d demo/run --mechanical open --out hardware --allow-export --renderer "$renderer" --style product --device cpu --spp 64
```

在 `first/overlay.png` 中，高亮区间位于编号 2 的线段上，沿光线穿过挡光环的材料厚度约为 **2.414756 mm**。
在 `second/overlay.png` 中，扩孔后同一条光线已通过。`--compare` 复用相机和图像尺寸，对比叠加光线前的底图，差异图为 `second/comparison/diff.png`。
请查阅 `narrow/report.json` 和 `open/report.json` 中的实体测量结果。扩孔后受阻样本从 36/97 降至 0/97。
在行程终点，97 条光线仍能全部通过，但两颗螺钉各有约 5.4331 mm³ 的干涉。若要渲染此位姿，请更换输出目录并加上
`--view --allow-export` 重新检查。

## 选取曲面或线段

使用**原图像素坐标**，左上角为 (0, 0)。`--layer frame` 查询工程网格，即使像素上有光线覆盖也是如此。
`--layer paths` 查询投影光路，`--layer clips` 查询已测得的受阻区间（若有）。请在线段内部选点，避开标记光晕。

```sh
os-optics-kit render3d pick first 532 336 --renderer "$renderer" --layer clips
os-optics-kit render3d pick first 532 295 --renderer "$renderer" --layer frame
os-optics-kit render3d pick lens-section 624 325 --renderer "$renderer" --layer frame
```

第一条命令应选中受阻区间，第二条选中挡光环内孔，第三条可能因透明界面返回 `ambiguous`（退出码 3），候选包含 `L5-S1`。未命中时退出码为 1。
将第二条命令唯一命中的机械实例选取结果保存为 UTF-8 JSON 文件 `pick.json`，用自己的 OS Mech 可执行文件路径替换
`os-optics-kit mechanical pick demo/before.json narrow pick.json --mech PATH` 中的 `PATH`。
仅当结果为 `ok` 时才使用 CAD 表面点和法向。接缝附近可能出现多义选取或未知投影结果，须保留不确定性。

在 Kit 环境中用 Python 直接从实测区间图层找到像素并查询。

```python
import os
import numpy as np
from os_optics_kit.render3d import render, pick

exe = ".render/Scripts/os-render.exe" if os.name == "nt" else ".render/bin/os-render"
manifest = render("demo/run", mechanical="narrow", out="detail", allow_export=True,
                  style="section", rays="checked", paths=("beam#0/96",), renderer=exe)
pixels = np.argwhere(np.load("detail/clips/segment.npy", allow_pickle=False) >= 0)
y, x = map(int, pixels[len(pixels) // 2])
print(x, y, pick("detail", x, y, layer="clips", renderer=exe))
```

- `render.json` 记录数据来源、相机、尺寸和实际后端。请完整保留输出目录。
  `objects.json` 将网格 ID 对应到零件、组合成员、光学面与机械实例。
  用 `frame/object.npy` 的帧内索引查 `frame/frame.json` 取得 ID，数组按 `[y,x]` 读取。
  深度沿相机前向计量，单位为 mm。世界坐标采用右手 DESIGN 坐标系，+Z 向上，单位为 mm。
- `paths/rows.json` 和 `clips/rows.json` 将线段范围（`first`、`count`）对应到原始标识。
  `clips/entries.json` 给出入口标记位置。叠加图会透过遮挡物投影有限采样线段，便于查看内部光路。
  不可依据图像重叠或亮度判断挡光或功率。

- 跳过背景索引 −1。渲染请求以及可能生成的 `meshes/` 数组含有导出的几何数据。
  请将整个目录（包括隐藏对象的信息）保密。

## 调整视图

- `engineering` 以透明方式显示光学元件。`section` 默认采用 `path_horizontal`。
  使用 `--offset 1` 将剖面向相机移动 1 mm。可选择 `--view front` 或 `--angles 60 24`
  （与光束轴的夹角和仰角，单位为度），用 `--focus mech/part/baffle` 取景，
  用 `--zoom 1.5` 放大，或用 `--perspective` 开启透视。只需复用取景而无需计算差异时使用 `--camera-from first`。
- 从对象表读取网格、光学面、成员、零件 ID 或类别，重复使用 `--hide` 或 `--only` 控制可见性。
  `--rays chief` 只保留主光线，`viewer` 显示查看器的主光线和瞳面采样，
  `checked` 显示经检查的光路，`none` 仅显示几何模型。
- 在 `--angles 132 79` 后加 `--roll -15` 可将画面逆时针旋转 15°。指定滚转角时须同时给出前两个角度。
  用 `--camera-from` 复用相机，在工程图中检查几何形状。

## Studio 布光与显示

`--style product` 可选 `--preset precision`（默认，强调轮廓光）、`product`（暖主光，补光较亮，
适合深色金属）或 `science`（明亮、低反差）。下面用扩孔后的检查结果同时显示两颗螺钉。

```sh
os-optics-kit render3d demo/run --mechanical open --out mount --allow-export --renderer "$renderer" --style product --preset product --angles 132 79 --roll -15 --perspective --denoise none --spp 32
```

| 显示选项 | `image` 返回的图像 |
|---|---|
| `--denoise kit`（默认） | Kit 平滑处理后的副本 `product.png`。OS Render 输出的 RGB 保留在 `frame/rgb.png`。 |
| `--denoise none` | 直接使用未经降噪的 `frame/rgb.png`。 |
| `--denoise optix` | 直接使用 OS Render 降噪后的 `frame/rgb.png`。必须明确指定 `--device cuda`。 |

Python 也可指定 `preset="product", angles=(132, 79), roll=-15, perspective=True, denoise="none"`。
保存的 RGB 图像经过色调映射，玻璃界面采用近似模型（标称折射率，缺失时取 1.5）。
降噪仅作用于显示像素，无法证明光学性能，也不会改变追迹结果。对比使用 Kit 平滑处理前的渲染帧。
比较设计时请保持布光和降噪设置一致。

## Windows 上可选的 Studio CUDA

```powershell
& $renderer doctor --device cuda
os-optics-kit render3d lens-run --out lens-cuda --allow-export --renderer "$renderer" --style product --device cuda --denoise optix --vram-mb 2048 --size 1920x1080 --spp 128
```

默认使用 CPU。不使用 OptiX 时，`auto` 允许回退。请求 OptiX 时，OS Render 必须在
`frame/frame.json` 中确认 `backend=cuda-studio`、无回退且 `studio_plan.denoiser=optix`，否则命令报错。
请根据 `backend` 和 `fallback` 报告实际执行情况。`--memory-mb`（主机内存）和 `--vram-mb`（显存）为估算预算。
必要时调低分辨率或每像素采样数（`--spp`）。工程图和剖视图最多支持 4,000,000 像素，
产品图最多支持 16,777,216 像素。智能体可通过 `os-optics-kit skills show render3d` 查看用法。
