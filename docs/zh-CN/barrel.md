# 镜筒

[os-optics-kit](../../README.zh-CN.md) · [English](../en/barrel.md) · 简体中文

只按玻璃设计的镜头，会放过真实镜筒本应挡住的光：没有打到下一片透镜的光线，或以大角度穿过两片透镜之间空隙的光线。
`os-optics-kit barrel` 给同轴的透镜或透镜组加一个示意性的镜筒，并测出它挡掉多少光。这一步是可选的，套件的其他功能不会
自动生成镜筒，也不需要它。

镜筒是追迹场景中的一个不透明零件，吸收照到它的全部光。它不是机械设计：没有螺纹、定位面、公差，也不考虑装夹应力。

```sh
os-optics-kit barrel generate lens.json --lens L1 --lens STOP --lens L2 --out housed.json --report barrel.json
os-optics-kit barrel compare housed.json --project lens.json --out compare.json
os-optics-kit barrel check housed.json --project lens.json
```

## 生成

`generate` 写出一个**派生 Project**：源 Project 的副本，再加上镜筒这一个零件。源文件不变，副本中的玻璃、光阑、光源和
观察面也都相同。Project 有多个配置时，用 `--configuration` 指定一个；副本只含这个配置。

用 `--lens` 列出要装进镜筒的每片透镜、每个光阑或每个复合单元。第一个决定轴线：沿镜筒的长度从它的原点量起，方向为它的
局部 +Z。

| 选项 | 含义 | 默认值 |
| --- | --- | --- |
| `--style straight` 或 `stepped` | 一个统一的内孔，或每片透镜一段内孔、台阶位于空气间隔中点 | `straight` |
| `--bore-radius MM`、`ID=MM` | 指定内孔半径，用于全部，或（阶梯筒）用于一片透镜 | 玻璃半径加间隙 |
| `--clearance MM` | 没有指定内孔时，玻璃与内孔的径向间隙 | 0.1 |
| `--wall MM` | 最薄处壁厚 | 2 |
| `--front-extension`、`--back-extension` | 在第一片透镜之前、最后一片透镜之后伸出的长度 | 2 |
| `--front-lip R[,T]`、`--back-lip R[,T]` | 端部的压边：内半径 `R`，厚 `T` | 无，`T` 为 1 |
| `--baffle Z,R[,T]` | 透镜之间空隙中的挡光环，从 `Z` 处开始；可重复 | 无，`T` 为 1 |
| `--facet-error MM` | 平面小面最多比圆壁靠外多少 | 0.02 |
| `--name ID` | 镜筒的零件 ID | `BARREL` |

尺寸取自玻璃（或光阑板）的外形，不取通光口径。报告列出每个元件的这两个半径、镜筒尺寸、你没有指定的取值
（`assumptions`）以及警告：外半径就等于通光半径的元件、筒内没有列出的其他透镜、已有的外壳、位于筒内的光源、透镜装不过去
的台阶。

内孔装不下玻璃时会拒绝，并给出所需半径（`BORE_INSIDE_GLASS`）。工具不会替你加大内孔，也不会切削玻璃。偏心或倾斜的元件
（`LAYOUT_NOT_COAXIAL`）、反射镜和棱镜（`LAYOUT_UNSUPPORTED`）、会插进透镜的环（`RING_MEETS_ELEMENT`）同样会被拒绝；引擎还会
检查成品 Project 中的零件是否重叠。只要被拒绝，就不写任何文件。

再次生成时，无论从源 Project 还是从已加镜筒的 Project 开始，都会替换这些透镜原有的镜筒。

### 复合单元

复合单元按它的 ID 整体装入。镜筒位于单元声明的包络之外，因为引擎不允许其他零件占用这个空间。从两个成员之间侧向射出的
光线会打到镜筒。不能在同一单元的成员之间加压边或挡光环。

### 小面

引擎把镜筒当作平面小面来追迹。每个圆壁是指定圆的*外切*正多边形：没有任何部分进入指定半径以内，向外最多超出
`geometry.wall_excess_mm`。`--facet-error` 越小，需要的小面越多；超出引擎的上限时，命令会给出可用的取值。

## 比较

`compare` 为每个光源发射一组光线，在没有镜筒和有镜筒时各追迹一次。只有两次追迹的起点、方向和权重完全相同，才会写出报告。

- 声明了 `system_aperture` 时，用等面积的光线填满入瞳；入瞳在没有镜筒的状态下确定。
- 没有声明时，准直高斯光束按 1/e² 轮廓用等功率的光线取样。细的探测光束只检验它自己经过的路径。
- `--beam-diameter MM` 改为沿每个光源的轴线填满该直径的平行光束。Project 没有 `system_aperture` 而要检验镜头的整个通光口径时使用。

两侧都包含玻璃处的损失（反射、吸收、通光口径），所以 `bare_fraction` 可能明显小于 1。

对每个光源和波长：

| 条目 | 含义 |
| --- | --- |
| `monitors` | 计入的观察面：位于透镜和镜筒之后的那些。只有没有其他观察面时，才使用镜筒内部的观察面；它之后的壁面造成的损失不会在它上面体现 |
| `bare_fraction`、`housed_fraction` | 到达透镜后方观察面的功率占发射功率的比例 |
| `lost_fraction` | 两者之差；`fraction_step` 是一条光线所占的比例 |
| `lost_share_of_bare` | 损失占无镜筒时到达功率的比例 |
| `blocked_by` | 挡住原本能到达的光线的壁面：零件、区域（`bore`、`front_lip`、`baffle_1`、`front_face` 等）、光线数、比例、沿镜筒的位置 |
| `classes.newly_blocked` | 穿过了每片透镜、现在被挡住的光线 |
| `classes.bypassing_blocked`、`bypassing_remaining` | 绕过某片透镜到达观察面的光线：现在被挡住，或仍能到达 |
| `classes.already_lost`、`already_lost_at` | 没有镜筒时也到不了的光线，以及它们终止的位置 |
| `pupil` | 到达光线在光瞳中的重心和范围，无镜筒与有镜筒 |

只有引擎报告光线终止在某个零件上，损失才归给这个零件。无法比较的视场状态为 `UNAVAILABLE`，带有代码和原因，没有数值；命令
此时以 2 退出（`INCOMPLETE`）。这种情况包括：扩展光源、既没有声明 `system_aperture`、也没有给出 `--beam-diameter` 的发散光束、起点在镜筒内的光源。默认每个
光源和波长追迹 96 条光线（`--rays`）。

## 镜筒不再匹配

镜筒带有一份记录，写明它是为哪些透镜、哪个配置、哪份处方生成的。加了镜筒的 Project 中透镜有改动，或（给出 `--project` 时）
源 Project 的透镜或配置有改动，`check` 回答 `STALE`，`compare` 则拒绝（`BARREL_STALE`）。重新生成即可。源 Project 的其他改动，
例如新增光源，会以 `source_changed_elsewhere` 说明。

镜筒是所保存 Project 的一部分。重新打开 Project、在查看器中隐藏这个零件，或改变页面的绘制方式，都不会把它从计算中去掉。

## 限制

- 壁面吸收全部光线，不模拟散射、壁面反射和鬼像。
- 损失请引用 `compare` 的结果，不要引用加了镜筒的 Project 的运行结果。小面只切到高斯光束边缘时，运行不会减少光束功率；引擎会
  在该次运行的问题列表中说明这一点。
- `compare` 不给出相对照度：它的比例只对自己的发射方式成立。`os-optics project sensor-imaging` 计算像点处的相对照度和 MTF，
  并把镜筒壁面当作遮挡物；请用同一份请求分别计算源 Project 和加了镜筒的 Project。它只追迹穿过各片透镜的光，不含绕过透镜的光。
