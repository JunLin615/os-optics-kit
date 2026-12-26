# 在工作台中嵌入查看器

[os-optics-kit](../../README.zh-CN.md) · [English](../en/viewer-embedding.md) · 简体中文

`os-optics-kit view --embed` 为 OS Optics 工作台（Web 或 Desktop）提供可放入 iframe 的[本地查看器](viewer.md)。本页是 Kit 与工作台之间的约定：查看器如何绑定和被找到、哪些页面可以嵌入它，以及工作台在显示 iframe、发送工作区数据之前如何确认嵌入的是它期望的那个查看器实例。

```bash
# 按启动器的方式运行：Desktop 工作台（dsh-app://app，也是默认父页面来源）
os-optics-kit view project.json --live --embed --ensure --parent-origin dsh-app://app
# Web 工作台须显式给出其确切来源
os-optics-kit view project.json --live --embed --ensure --parent-origin http://127.0.0.1:5173
```

`--embed` 从不打开浏览器（隐含 `--no-open`）：由工作台嵌入查看器。

## 前提：IPv4 回环

v1 工作台在 Windows、Linux x86_64 和 macOS 上都需要 IPv4 回环地址（`127.0.0.1`）。嵌入模式的查看器显式绑定 `127.0.0.1` 上的 IPv4 套接字（除非给出 `--port`，否则端口为 0），保持其打开，并把操作系统分配的端口发布为规范 URL `http://127.0.0.1:<port>/`。它从不使用主机名、通配地址或 IPv6 绑定或重试。以下情况在发布任何描述文件之前以退出码 4 结束，并在 stderr 输出 JSON 错误：

| 错误码 | 原因 |
| --- | --- |
| `EMBED_HOST_INCOMPATIBLE` | `--host` 不是 `127.0.0.1`（例如 `localhost`、`::1`、`0.0.0.0`） |
| `EMBED_BIND_FAILED` | 无法绑定 IPv4 回环套接字（没有 IPv4 回环，或端口已被占用） |
| `EMBED_ORIGIN_INVALID` | `--parent-origin` 不是下文允许的形式 |
| `EMBED_ENDPOINT_UNPROTECTED` | 无法保证描述文件私有（见下文） |
| `EMBED_ENDPOINT_BUSY` | 另一个启动进程持有描述文件锁超过 120 秒 |

`--parent-origin`、`--endpoint-file` 和 `--ensure` 需要配合 `--embed`；`--embed` 不能与 `--once` 同用。普通 `view`（不带 `--embed`）行为不变：不发布任何文件，沿用原有的主机与嵌入规则。

嵌入模式的查看器只应答 `Host` 头为其规范地址 `127.0.0.1:<port>` 的请求；其他主机名（包括 `localhost`）得到 `403 FORBIDDEN_HOST`。

每个响应都请求浏览器为查看器分配独立进程（`Origin-Agent-Cluster: ?1`）。因此在 Chromium 中，由 `127.0.0.1` 提供的工作台在查看器绘制复杂场景时仍能及时响应点击和输入。

## 嵌入策略

嵌入模式下的每个响应都不带 `X-Frame-Options`，并发送 `Content-Security-Policy: ... frame-ancestors 'self' <父页面来源>`。父页面来源属于该查看器实例，与其监听地址分开配置，用 `--parent-origin ORIGIN` 指定（可重复，指定后替换默认值）。默认值只有 `dsh-app://app`，即 DSH Desktop 提供工作台页面的来源。任何 `http(s)` 父页面来源都不会被默认允许：Web 工作台须显式给出自己的来源，通常是提供它的确切 `http://127.0.0.1:<port>` 或 `http://localhost:<port>`，因为允许来源上的任何页面都能嵌入查看器，并在通过校验后接收其选择消息。端口按浏览器序列化来源的方式以规范十进制比较：`http://127.0.0.1:05173` 记为 `http://127.0.0.1:5173`，协议的默认端口会被省略。

来源可以是以下几种：

- `http://HOST[:PORT|:*]` 或 `https://...`（DNS 名称或 IPv4 字面量）；
- Desktop 的确切来源 `dsh-app://HOST`：`dsh-app` 协议，主机为单个 DNS 标签，不带端口、路径、用户信息或通配符。它会按浏览器序列化来源的方式转为小写，`DSH-APP://APP` 记为 `dsh-app://app`。它只允许这一个来源。以 `--parent-origin dsh-app://app` 启动的查看器拒绝以下所有来源：
  - 更新窗口所用的 `dsh-app://shell` 及其他任何主机（`dsh-app://main`、`dsh-app://appx`、`dsh-app://app.evil`）；
  - `dsh-app://app:1234`、`dsh-app://app/path`、`dsh-app://user@app` 和 `dsh-app://*`；
  - `dsh-other://app` 和 `dsh-app-evil://app`；
  - `http://app`、不透明的 `null` 和 `file://`；
- 仅协议来源 `dsh-app:`，它允许所有 `dsh-app://<host>`。显式给出时仍被接受，以兼容尚不支持确切来源的旧版启动器。这是唯一接受的仅协议来源：`chrome-extension:`、`moz-extension:`、`ws:`、`file:` 等其他协议都会被拒绝，因为仅协议来源会允许该协议下的所有页面。

OS Optics 启动器传入确切的 `dsh-app://app`。默认值也采用确切来源，原因如下：默认值只用于未给出 `--parent-origin` 的启动，而在 `dsh-app` 协议下嵌入查看器的工作台只有 DSH Desktop 从 `dsh-app://app` 提供的那一个。其他 `dsh-app` 主机（如更新窗口所用的 `shell`）不是工作台，不得嵌入查看器。仍传入 `dsh-app:` 的旧版启动器照常工作，因为它显式给出了该值。

显式给出的 `:*` 端口（如 `http://127.0.0.1:*`）可以接受，但范围宽得多：它允许**该回环主机上任意端口提供的任何页面，包括同一台机器上其他操作系统用户运行的服务器**，这些页面可以嵌入查看器并在通过校验后接收其选择消息。应优先使用确切端口；使用 `:*` 来源时，`view` 会在 stderr 输出一行 JSON `{"warning": {"code": "EMBED_PARENT_ORIGIN_WILDCARD", ...}}`。Chromium 在 `frame-ancestors` 中拒绝 `http://[::1]:*`，因此 IPv6 字面量来源会被拒绝：**v1 不支持从 `[::1]` 提供的工作台**，请从 `127.0.0.1` 或 `localhost` 提供。

**DSH Desktop 的要求。** Chromium 和 Electron 会把未注册自定义协议页面的来源序列化为不透明的 `"null"`。查看器将这种来源视为未认证，`frame-ancestors dsh-app://app` 也不匹配它。DSH Desktop 必须把 `dsh-app` 注册为标准、安全协议（Electron 中为 `protocol.registerSchemesAsPrivileged([{scheme: "dsh-app", privileges: {standard: true, secure: true}}])`），使其页面来源为 `dsh-app://<host>`。自动化浏览器测试覆盖：

- `http` 父页面；
- 对不透明父页面的拒绝；
- 桥接脚本与服务器的来源规则一致。

Electron 是否接受 `frame-ancestors dsh-app://app`，须在 Desktop 运行环境中验证。

普通查看器保持 `X-Frame-Options: SAMEORIGIN` 和 `frame-ancestors 'self'`。

## 端点描述文件

监听器绑定完成、校验路由可以应答之后，查看器发布描述文件，默认为工作区中的 `.os-optics/run/viewer.json`（`--endpoint-file FILE` 可指定其他位置）。给出 `--tree` 时，工作区就是查看器提供的设计树工作区（`--tree DIR`，或不带参数的 `--tree` 找到的工作区），因此描述文件总位于其所指的设计树中。未给出 `--tree` 时，工作区由 `PATH` 而非当前目录决定：`PATH` 所在目录（运行目录则为其自身）及其上级中最近的含 `.os-optics/VERSION` 的目录，否则为 Project 文件或运行目录所在的目录。文件为紧凑的 ASCII JSON（非 UTF-8 路径会被转义，读回时完全一致），成员包括：`schema`（`"os-optics-kit.viewer-endpoint"`）、`schema_version`（1）、`url`、`origin`、`host`、`port`、`pid`、公开随机标识 `instance_id`、`kit_version`、`workspace`、`tree_root`（查看器提供的设计树工作区（`--tree`），否则为 `null`）、`channel`、`input`（解析后的输入，非机密：`kind`、`path`、`project`、`run`、`configuration`、`live`、`evaluate`）、`embed`（`{"enabled": true, "parent_origins": [...]}`）、`started_at`（UTC），以及单独的每实例密钥 `secret`（32 字节密码学随机数，无填充 base64url）。

每次启动都会一起生成新的 `instance_id` 和 `secret`。发布是原子的（同目录临时文件，刷盘后改名覆盖）。正常停止（Ctrl-C、SIGTERM；Windows 上还有 Ctrl-Break）时，若描述文件仍指向本实例则将其删除；崩溃遗留的描述文件会被下文的健康检查识别。取得锁之后启动失败（没有 IPv4 回环、输入无法加载）时，会在仍持有锁的情况下删除其查看器未通过健康检查的描述文件，因此失败的启动不会留下过期描述文件。

**保护。** 这些权限用于隔离操作系统用户；与查看器拥有相同文件权限的进程在此边界之内。

- POSIX：描述文件所在目录须属于当前用户、不是符号链接、权限为 `0700`；默认的 `.os-optics/run` 会被创建或收紧为此权限，其他目录必须已是私有。直到文件系统根目录的每一级上级目录（按写出的路径和解析符号链接后的路径各检查一遍）都须属于当前用户或 root，且不能被其他用户写入（像 `/tmp` 这样的粘滞目录除外，与 ssh 的 `StrictModes` 相同），以免路径上的任何目录被替换。组可写的上级目录只有在是粘滞目录，或（与 Debian 的 OpenSSH 相同）其所属组是所有者的私有组时才被接受：是所有者的主组、组名与所有者用户名相同、除所有者外没有成员，且不是其他用户的主组。因此在用户私有组下以默认 `umask 002` 创建的目录（Debian、Ubuntu）可以使用；可被与其他用户共享的组写入的目录，或无粘滞位而人人可写的目录，仍会被拒绝；描述文件所在目录本身仍须为 `0700`。在不枚举用户和组成员的目录服务（关闭枚举的 SSSD 或 LDAP）下，Kit 看不到与所有者共用主组的其他用户，因而无法检测共享的主组：在这类系统上，请让工作区及其上级目录不可被组写入（`chmod g-w` 或 `umask 022`）。之后描述文件、其临时文件和锁都相对于已检查目录的打开句柄创建、改名和删除，而不经过可能被中途替换的路径；描述文件及其临时文件以 `0600` 独占创建，不受 umask 影响。
- Windows：默认目录用 `icacls` 设置受保护的 ACL，`icacls` 以 Windows 系统目录中的完整路径运行（从不在当前目录或 `PATH` 中查找）：移除继承项，仅当前用户 SID（从进程令牌读取）拥有完全控制，并由目录中新建的文件继承。之后每个描述文件目录（默认目录或 `--endpoint-file` 指定的目录）都会被读回检查：须属于当前用户（或 SYSTEM、Administrators），且受保护的 DACL 不授予其他任何人访问权限（本就能读取任何文件的 SYSTEM 和 Administrators 除外）；不满足的目录会被拒绝，而不是被修改。写入或读取的每个文件都通过其句柄以同样方式检查。不保存访问控制的驱动器（FAT32 或 exFAT，如大多数 U 盘，以及许多网络共享）会被立即拒绝：工作区位于这类驱动器时，请用 `--endpoint-file` 指定 NTFS 驱动器上一个新文件夹中的文件（例如 `%LOCALAPPDATA%` 下），查看器会像对默认目录一样创建并保护该文件夹。
- 无法建立保护时，查看器以 `EMBED_ENDPOINT_UNPROTECTED` 退出，不发布任何内容。

运行目录中有内容为 `*` 的 `.gitignore`，描述文件及其锁不会被提交；案例清单与打包会跳过 `.os-optics/run/`；密钥不会出现在启动记录、响应、URL 或日志中。

## `--ensure`

`--ensure` 先获取描述文件锁；只有当描述文件所指查看器属于同一工作区、Kit 版本、父页面来源、直播通道、设计树（`tree_root`：带 `--tree` 的启动不会复用没有设计树的查看器，反之亦然）和输入（解析后的 `PATH`、`--project`、`--run`、`--configuration`、`--live`、`--evaluate`），显示的内容与本会话的权限一致，且通过带认证的健康检查时才复用它：CLI 向 `http://127.0.0.1:<port>/api/embed/health`（发布的字面地址；重定向视为检查失败，从不跟随）发送新的随机数，并用描述文件中的密钥校验应答中的 HMAC，密钥不离开 CLI 进程。健康应答为 `{v, nonce, instance_id, proof}`：MAC 覆盖查看器的来源、工作区（路径文件系统字节的 SHA-256）和进程号，CLI 从描述文件中取得这些值，因此工作区路径和进程号从不出现在响应中。复用时打印该查看器的记录（`"reused": true`）并以 0 退出；否则以新身份启动查看器，替换描述文件并在前台提供服务（由启动器以后台方式运行）。此时启动记录的 `embed` 含 `"reused": false` 和 `"replaced"`：若本次启动替换了仍在运行的查看器的描述文件，则为该查看器的 `{"pid", "instance_id"}`（它继续运行但不再被发布，直到被停止），否则为 `null`。不带 `--ensure` 的启动同样如此。同一工作区的两个 `--ensure` 会在锁上排队，因此共享同一个查看器。

只有工作区中存在[团队交付或由宿主计量的交付](delivery.md)时，各会话可查看的内容才会不同。此时查看器只供启动它的会话复用。在宿主会话之外启动的查看器显示全部内容，因此未被任何交付拒绝的会话也可以复用它。描述文件的 `session` 是启动会话 ID 的 SHA-256，没有会话时为 `null`。

## 身份桥接

嵌入模式下，查看器自身的页面（`/`、`/audit`）载入 `/assets/embed-bridge.js`，通过 `postMessage` 与父窗口通信；每条消息都含 `type` 和 `v: 1`：

- 工作台 → 查看器 `os-optics.auth.challenge`：`nonce`（至少 32 字节随机数，无填充 base64url）、`instance_id`，以及可选的 `downloads`（工作台能保存 ZIP 时为 `["zip"]`）和可选的 `actions`（工作台能执行重新计算时为 `["recompute"]`）；
- 查看器 → 工作台 `os-optics.auth.proof`：`nonce`、`instance_id`、`proof`；随后发送 `os-optics.ready`（实时页面另带 `layout` 和 `example`）；
- 工作台 → 查看器 `os-optics.select`、`os-optics.insets`、`os-optics.theme`（`theme`：`"light"` 或 `"dark"`）、`os-optics.locale`（`locale`：`"en"` 或 `"zh-CN"`）；查看器 → 工作台 `os-optics.selection`；
- 工作台 → 查看器 `os-optics.example.show`（可选 `case`；仅当实时页面的 `ready` 带有 `capabilities: ["examples"]` 时，见下文“自带示例”）；
- 工作台 → 查看器 `os-optics.select` 的 `session` 与可选的 `lineage`（仅当实时页面的 `ready` 带有 `capabilities: ["scope"]` 时，见下文“对话范围”），以及 `design` 与 `scope`（`capabilities: ["design-scope"]`，见下文“需求范围”），以及 `user_choice: true`（`capabilities: ["scope-choice"]`，见下文“在工作台中选择的范围”）；
- 工作台 → 查看器 `os-optics.context`（`context_id`；`capabilities: ["context"]`，见下文“焦点上下文”；其余成员属于工作台，页面不读取）；查看器此后发送的每条 `os-optics.selection` 都带有该 `context_id`；
- 工作台 → 查看器 `os-optics.layout`（`layout`：`"workspace"` 或 `"presentation"`；仅当实时页面的 `ready` 带有 `capabilities: ["layout"]` 时，见下文“布局”）；
- 查看器 → 工作台 `os-optics.download`（`instance_id`、`filename`、`mime`、`data`；`ready` 带有 `capabilities: ["download"]`，见下文“经由工作台保存文件”）；
- 查看器 → 工作台 `os-optics.recompute`（`instance_id`、`request_id`、`attempt`、`case`、`argv`、`command`、`run_dir`；实时页面，`capabilities: ["recompute"]`，且工作台的质询带有 `actions: ["recompute"]`，见下文“重新计算”）；
- 工作台 → 查看器 `os-optics.recompute.status`（`request_id`、`state`，可选的 `reason` 和 `message`）。

**焦点上下文。** 嵌入式查看器的每个页面都在 `capabilities` 中带有 `"context"`。在多个对话之间共用一个查看器的工作台，可以在通过校验后、每次焦点变化时发送 `os-optics.context`，其中 `context_id` 为 1 到 128 个不含空格的可打印 ASCII 字符（其他取值会被忽略）。此后页面发送的每条 `os-optics.selection` 都带有这个 `context_id`，页面并立即重新发送当前选择，使工作台能拒绝为之前的焦点所做的选择。同一来源再次质询时（工作台在证明过期前会重新质询，焦点并未变化）该 id 保留；另一来源完成证明，或页面背后的服务器重启后，页面发送的选择不带它，直到工作台再次发送 `os-optics.context`。从不发送 `os-optics.context` 的工作台照旧收到不带 `context_id` 的选择。

**外观与语言。** 嵌入模式下由工作台决定主题和语言：在 `ready` 之后、工作台设置或其所跟随的系统值变化时、以及重新连接后，发送已解析的 `theme`（绝不发送 `"system"`，由工作台自行解析）和 `locale`。任何中文区域设置都映射为 `"zh-CN"`，其余映射为 `"en"`；查看器忽略其他取值。查看器应用宿主的值但不保存，收到第一个宿主值后隐藏自身的主题和语言控件（根元素带 `data-host-prefs="1"`），嵌入时从不保存选择，若 1.5 秒内未收到宿主的主题则跟随系统。独立运行时，查看器在 `localStorage` 中保存用户自己的选择（`os-optics.viewer.theme`：`system`、`light` 或 `dark`；`os-optics.viewer.locale`：`system`、`en` 或 `zh-CN`），由 `/assets/prefs.js` 在首次绘制前应用；`?lang=en|zh` 查询参数优先于已保存的语言，直到用户在页面上重新选择。两个页面都提供跟随系统、浅色和深色三种外观：独立运行时，经典页面的“外观”控件与实时页面语言按钮旁的紧凑控件设置同一个已保存的选择，因此重新加载后以及在两个页面之间切换时都保持不变。窗口宽度不超过 900 px 时，实时页面用一个齿轮按钮（“设置”）代替主题控件和语言按钮，它打开一个包含两者的小菜单（跟随系统、浅色、深色；English、简体中文），原地设置同一组已保存的选择；嵌入模式下两种形式都不显示。每种主题都覆盖整个实时页面，包括 3D 舞台。浅色主题把舞台绘制为“纸上的墨迹”：浅色背景和地面、灰色的光学平台，光线以常规混合绘制，每个波长的颜色保持其色相（近红外和紫外保持各自的伪彩色），仅在需要时加深，直到与纸面的对比度达到 3:1；席位与平台之间的光流、标签栏、席位、结果、仪表盘、弹出层和控件随之切换。深色主题即直播风格：光线叠加在深色舞台上，平台和每个波长同样提升到 3:1。追迹光线始终比结果出现前绘制的示意光线更醒目。两种主题下每条光线都画在其追迹路径上；多个波长的光束同路传播时（如消色差透镜的 F、d、C 光），后画的光束线宽更窄（波长最长者最宽），每种颜色在下一种外侧露出一圈边缘，且全部终止于各自的光斑：区分它们的只是线宽，光线位置从不移动。两个页面都原地切换语言和主题（镜头、光学平台、正在直播的案例、选中项、正在运行的尝试和已打开的面板保持不变；舞台只改变颜色，不重建场景）。嵌入模式下，两个页面在收到宿主的第一个主题之前都保持隐藏（最多 1.5 秒，期间显示工作台的背景），因此宿主主题与系统主题不同时不会闪现另一种主题。经典（审计）页面会把自己的主题原地传给引擎的光学仿真视图：从首次绘制开始，每次切换时，以及经由实时页面的 `A` 键和设计树的 Inspect ↗ 打开时都是如此。视图的工具栏、图例、标签和页脚始终跟随主题；当引擎支持场景主题时，3D 场景也随之切换；使用 os-optics 0.17 及更早版本时，3D 场景在两种主题下都保留深色背景，后续引擎版本发布后无需更新 Kit 即可获得随主题切换的场景。切换主题时镜头、选中项和场景保持不变，引擎的“保存 PNG”从不跟随界面主题。两个页面都遵循 `prefers-reduced-motion`（此时实时页面的镜头默认固定为全景，除非 `?camera=` 另行指定）。DOM 事件 `os-optics:theme` 和 `os-optics:locale` 向页面各部分报告每次应用的宿主值。

`proof` 是以解码后的密钥为键、对紧凑 JSON 数组 `["os-optics.viewer-auth.v1", nonce, instance_id, viewer_origin]` 的 UTF-8 字节计算的 HMAC-SHA-256（`viewer_origin` 即描述文件中的 `origin`），以无填充 base64url 表示。工作台以常量时间比较校验，只接受一次、只针对刚发送的 nonce 且在超时之前，校验通过后才显示 iframe 并发送工作区上下文。Kit 的参考校验函数是 `os_optics_kit.viewer.embed_auth.verify_descriptor_proof(descriptor, nonce, origin, proof)`。

查看器页面从不持有密钥：收到父窗口的挑战后，页面向自身服务器请求证明（`/api/embed/proof?nonce=&instance_id=`，只针对本实例），再发送到父窗口的确切来源。若把密钥注入页面，任何能经回环读取页面的本地进程都能拿到它。

校验路由拒绝 `Sec-Fetch-Site` 表明来自其他站点或来源的浏览器请求，因此其他网页无法使用它们。没有该请求头的请求（本地进程、非浏览器客户端）会得到应答，因此本地进程可以让存活的查看器对其选择的 nonce 签名。这在 v1 威胁模型下可以接受：MAC 绑定了查看器自身的来源和实例标识，此类进程得到的只是"持有本实例密钥者在 `http://127.0.0.1:<port>` 提供服务"这一事实，这正是工作台要校验的内容；而事后占用过期描述文件端口的进程无法取得已结束实例的密钥，因而无法为过期描述文件伪造证明。拥有当前用户文件权限的进程本就能读取描述文件，不在 v1 边界之内。

桥接只接受 `event.source` 为 `window.parent`、`event.origin` 与某个允许的父页面来源匹配、与浏览器报告的实际祖先来源一致、且既不是 `"null"`（不透明来源，v1 视为未认证）也不是查看器自身来源的消息。只有在回答挑战之后，才接受应用消息、发送 `ready` 和 `selection`，且只针对发出该挑战的来源。新的有效挑战会撤销已有认证直到再次应答；针对其他 `instance_id` 的挑战得不到证明；页面背后的查看器重启后认证失效：通过校验后页面发出的每条消息都会先重新读取 `/api/embed/config`，只有其仍指向已认证实例时才发送，页面也每秒检查一次，因此已打开的页面绝不会替同一端口上的新实例发言。

**自带示例。** 实时页面在 `ready` 中带有 `capabilities: ["examples"]`；审计页面不带此成员。工作台看到它后，可以发送 `os-optics.example.show`，其中可选的 `case` 指定一个随 Kit 提供的案例（不指定时使用查看器的默认示例）。实时页面的 `ready` 以 `example` 写明这个默认示例：`{"name", "title", "title_zh"}`，即 `/api/examples` 中由其 `default` 指定的条目（查看器没有示例时省略），使工作台能如实描述它所提供的示例，而不是自行许诺。页面在发送 `ready` 之前读取该列表（只是简短的读取，从不计算示例）。页面随即在舞台上以只读方式显示该案例，并用页面当前语言标明这是示例，同时显示其追迹光线和目标结果，两种主题下都是如此。点击“返回你的项目”、按 Esc，或工作台选中项目自身的内容（带 `node_id`、`case`、`attempt` 或 `auto` 的 `select`；仅有焦点上下文时示例保持显示）都会回到项目。示例显示期间，项目的面板暂时隐藏，项目中的案例仍在后台继续运行。示例来自 Kit 中无需目录的案例：即 `cases.json` 条目中 `"catalog": null` 且带有 `project.json` 的案例。查看器服务器在首次请求时用引擎计算该示例，计算在私有临时目录中进行，完成后立即删除该目录，内存中只保留场景和简短摘要（`/api/examples`、`/api/examples/<name>`、`/api/examples/<name>/scene`）。整个过程不调用模型，不下载任何内容，也不读写工作区。该消息与其他应用消息遵循相同的接受规则：只在校验通过后、且只接受来自已认证父页面的消息。`case` 不是合法案例名，或 `instance_id` 指向其他实例时，消息会被忽略；名称合法但不是示例时，页面显示提示并提供返回入口。

**对话范围。** 实时页面的 `capabilities` 中还带有 `"scope"`。通过校验后，工作台在焦点变化时以及重新连接后，用 `os-optics.select` 的 `session`（最多 300 个字符的字符串）与可选的 `lineage`（最多 8 个这样的字符串：它所回退自的对话，由新到旧）告知当前焦点对话。页面随后只显示该对话的工作：属于它的设计案例，是含有记录了其中某个 id 的尝试的案例（`live run --session`，默认取工作台的 `DSH_OSO_ROOT_SESSION_ID`）；尚无此类案例时，平台为空，显示一张等待卡片；用户锁定其他对话的某个案例时，它显示在一条说明“这是参考结果”的横幅下（见查看器指南“在工作台中”，那里也说明了范围选项和页面所显示的需求）。`selection` 消息以 `scope` 写明状态：`"off"`（未告知对话：与不具备该能力时一样显示所有设计）、`"waiting"`、`"own"` 或 `"reference"`。不带 `session` 的 `select` 不改变范围；同一消息中的 `case` 或 `attempt` 在所告知的对话中判断。工作台若看不到 `"scope"` 能力，说明对方是较早的实时页面，会显示工作区中的所有设计，工作台应当如实说明。

**需求范围。** 实时页面的 `capabilities` 中还带有 `"design-scope"`。这时 `os-optics.select` 还可以给出对话的需求 `design`（它的 id，`d-...`；`null` 表示没有）和页面列出的范围 `scope`。协议沿用原来的名称：`design` 就是需求，`scope` 的取值不变。`"design"`：需求 `design` 的结果（不论由哪个对话发布）及其设计树，页面上写作“当前需求”，给出 `design` 时这是默认值；`"conversation"` 且给出 `design`：同一个需求，并打开“只看本对话”筛选；`"conversation"` 而没有 `design`：该对话自己的运行，与上文“对话范围”相同，没有给出 `design` 时这是默认值；`"workspace"`：工作区里每个需求一张只读卡片，没有需求的记录显示为“历史记录”（工作区里没有需求时，照旧列出全部案例）。`session`、`design` 或 `scope` 有任何变化，页面自己的范围状态都会重置；三者都没给出的 `select` 不改变范围。查看者可以在页面上改选另一个范围、切换筛选，或从工作区的卡片中打开一个需求；这些选择一直保留，直到工作台给出与之前不同的对话、需求或范围。`selection` 消息以 `scope` 写明页面所显示的内容：工作区范围为 `"workspace"`，查看者从卡片中打开某个需求时也仍是 `"workspace"`（因为工作台要的是工作区）；其他情况为上文的 `"waiting"`、`"own"` 或 `"reference"`。筛选属于页面自己，不是协议的一部分，回报的状态也不随它变化。

**在工作台中选择的范围。** 实时页面的 `capabilities` 中还带有 `"scope-choice"`。工作台若有自己的范围控件（例如标题栏菜单中的“浏览全部设计”和“返回此设计”），在查看者于该处作出选择时，在所发送的 `os-optics.select` 中加上 `user_choice: true`，并照常给出范围（`session`、`design`、`scope`）。页面随即放弃自己的选择（范围、筛选、从卡片中打开的需求），改为显示该消息所要求的内容，即使它给出的对话、需求和范围与之前相同。因此工作台可以让自己的控件跟随回报的 `scope`，而不会让下一条 `select` 撤销查看者在页面上的选择：只有查看者在工作台中作出的选择才带 `user_choice`。`user_choice` 为其他取值，或 `select` 中 `session`、`design`、`scope` 都没有给出时，什么也不改变。

**布局。** 实时页面的 `capabilities` 中还带有 `"layout"`，其 `ready` 写明当前布局（`layout`）。通过校验后，工作台可以发送 `os-optics.layout`，`layout` 为 `"workspace"`（嵌入时的工程工作区，宿主没有指定布局时显示它）或 `"presentation"`（直播式展示外观，独立打开时的默认值）。页面随即在根元素上设置 `data-os-optics-layout`，并派发 DOM 事件 `os-optics:layout`（`{layout}`），供页面的布局代码使用。该选择属于宿主，从不保存。其他取值、通过校验之前的消息，以及发给不具备该能力的页面（审计页面和经典页面）的消息都会被忽略。
在工作台中，展示外观不显示自己的品牌角（工作台的顶栏已写明产品名），并按 iframe 的大小完整显示文字：标签页与其名称同宽（名称比窄 iframe 的标签栏更宽时换到第二行），席位的名称和智能体、结果的各行以及仪表盘的命令行都换行显示而不截断，活动通道完整写出每个案例的名称（一行放不下时续写到下一行，轨迹画在名称下方）。iframe 宽度不足 640 px 时，席位收为窄栏，每个席位显示颜色和计数，其下换行写出案例名；仪表盘只显示命令和活动通道；宽度不足 400 px 时，这两者各占仪表盘的整个宽度，在仪表盘内滚动切换。特写镜头的说明文字换行显示。工作区的工具栏在空间不足时把控件换到下一行，而不是超出 iframe；诊断抽屉最多两行仪表高（其余部分滚动），舞台至少保留同样的高度。

**经由工作台保存文件。** 工作台嵌入查看器时不带 `allow-downloads`，因此页面自己发起的下载在那里什么也保存不了。为此，嵌入的查看器的每个页面都在 `capabilities` 中列出 `"download"`，并在通过校验后把下载交给工作台，而不是自行下载：例如审计页面 3D 视图的 **保存 PNG**，无论审计页面是被工作台直接嵌入，还是显示在实时页面的检查覆盖层中（覆盖层中的页面把文件交给实时页面，由实时页面发送）。消息为 `os-optics.download`，包含：

- `filename`：文件自身的名称经过安全处理后的结果：取路径的最后一段，`[A-Za-z0-9._ ()-]` 之外的字符替换为 `_`，去掉开头的点和空格，连同扩展名最多 120 个字符。只发送扩展名为 `.png`、`.csv`、`.json`、`.txt` 和 `.zip` 的文件；
- `mime`：该扩展名对应的类型（`image/png`、`text/csv`、`application/json`、`text/plain`、`application/zip`）。文件自身的类型是其他类型（`application/octet-stream` 除外）时不发送；
- `data`：文件字节的标准 base64 编码，解码后最多 25 MiB。

只有工作台在校验请求的 `downloads` 中列出 `"zip"` 时，才发送 `.zip`（制图工作台的 **导出全部图层**）。否则制图工作台每隔 1.2 秒逐张发送 PNG，并在页面上说明。

工作台在自己的页面中保存文件（走它的下载或保存流程）；它只接受来自已认证 iframe、且来源完全一致的消息，并再次检查名称、类型和大小。查看器不发送的文件（其他扩展名、更大的文件、校验通过之前）交给页面自己的下载，工作台的 iframe 可能拒绝。以 `Blob` 给出的文件当即按其类型和大小判断；以 `blob:` URL 给出的文件只能在点击之后读取，若读取后发现不是可发送的文件（或已失效），就在那时改由页面自己下载，如同从未发送。独立打开的页面（单独的浏览器标签页）照旧直接下载。

**重新计算。** 查看器自身不启动运行。已完成的尝试没有当前结果时（`pending`、`replaced`、`other-input` 或 `not-current`），Live 页面会在结果旁说明原因，并显示一条 `live run` 命令，用于在独立的运行目录中重新计算，成为一次新的尝试，可在终端运行或交给助手。即使 iframe 没有 `clipboard-write` 权限，复制按钮也能使用。实时页面在 `capabilities` 中列出 `"recompute"`。

能自行执行重新计算的工作台在质询中以 `actions: ["recompute"]` 声明。页面随后还提供 **在应用中重新计算**，只在用户按下时（从不自动）发送 `os-optics.recompute`：

- `request_id`：本次请求的标识（`[A-Za-z0-9_-]{8,64}`），每个答复都要带上；
- `attempt`（`"<case>/<n>"`）和 `case`：要重新计算的尝试及其设计；
- `argv`：`os-optics-kit` 的参数，总以 `"live", "run"` 开头。桥接脚本从自己的服务器读取（`/api/live/cases/<case>/attempts/<n>/recompute`），从不取自页面；
- `command`：同一条命令的单行形式，供工作台记录；
- `run_dir`：新尝试的运行目录。

工作台用自带的 Kit 以参数列表执行 `argv`，不经过 shell，并在查看器所服务的工作区中运行。`argv` 不以 `"live", "run"` 开头，或路径超出该工作区时，应拒绝请求。工作台以 `os-optics.recompute.status` 答复，带同一个 `request_id`，`state` 为：

| `state` | 含义 | 页面 |
| --- | --- | --- |
| `"started"` | 运行已开始 | 说明应用正在重新计算，新运行结束前按钮不可用 |
| `"refused"` | 未开始运行 | 按 `reason` 说明原因，按钮恢复可用，命令保留 |
| `"failed"` | 运行开始后未完成 | 说明失败；旧记录保持不变，按钮恢复可用 |
| `"finished"` | 运行已结束 | 显示内容由新尝试自身的结果决定 |

`reason` 是可选代码（`[A-Z][A-Z0-9_]{0,63}`）：`WORKSPACE_READ_ONLY`（工作台无权写入工作区：页面说明受限的操作和下一步，即在可写入该工作区的环境中运行命令）、`BUSY`、`DECLINED`、`KIT_UNAVAILABLE`，或其他代码（页面按一般拒绝处理）。`message`（至多 300 个字符）以纯文本显示在其下方。页面未发送过的标识、终态之后的答复和其他 `state` 都会被忽略。

工作台若要先请查看者确认再运行，可以先答复 `state: "confirming"`（不是终态）：页面随即提示在应用中确认，按钮保持关闭，最多等待 10 分钟的下一个答复，而不是 10 秒后就说应用没有响应。较早的页面会忽略 `"confirming"`。

页面在新的质询之后、以及认证暂时结束（配置检查超时）之后都保留已发出的请求：同一来源应答下一次质询后，它对这些请求的答复照常被接受。质询等待证明期间不接受任何消息，因此落在这段时间内的答复，工作台应在证明之后再发送。只有查看器实例变化，或另一个来源通过校验时，这些请求才会被丢弃，结果卡片随即说明应用可能仍在重新计算。10 秒内没有答复时，页面说明应用没有响应，并指向命令；`"started"` 之后 120 秒内没有出现新运行时，页面说明这一点，按钮恢复可用。没有该能力的工作台（较早版本）和独立页面只显示命令。

新运行是一条独立的记录：旧尝试保留自己的记录和缺失的光束，从不借用新运行的光路。新运行开始后（它写入命令给出的运行目录），旧尝试的卡片会指明它，并提供 **查看 a*N*** 将其切换到台上。**制图** 只对台上那次自身结果有效且已显示的尝试开放，因此切换到其他设计或工程后、以及重新计算失败后都保持不可用。

在 Desktop 中，请让查看器位于与工作台不同的来源，并让 iframe 保留其实际来源（例如 `sandbox="allow-scripts allow-same-origin"`）。本身处于沙箱中的工作台文档（不透明的 `"null"` 来源）会被拒绝：查看器从不向它发送证明。工作台需在存活探测和 iframe 导航中都确保经重定向后仍停留在发布的目标地址。嵌入模式下，查看器的页面与重定向响应带有 `Cross-Origin-Resource-Policy: cross-origin`，使工作台对发布地址发起的无凭据 `no-cors` 存活探测不会被浏览器拒绝；JSON 接口与静态资源仍为 `same-origin`，能否嵌入页面仍由 `frame-ancestors` 决定。

v1 证明用于防止工作台读取到过期描述文件、而该端口已被另一个（没有密钥的）进程占用的情况。具有相同文件权限的恶意代码和通用的中继攻击不在 v1 威胁模型之内。

## 在实时页面内检查

工作台嵌入查看器时不允许弹出窗口，因此在新标签页打开的链接在那里什么也打不开。嵌入时，实时页面因此在自身之内打开审计页面。这涵盖设计树的 **Inspect ↗**、每一行的 ↗、树详情中的尝试链接、版本树中的 ↗ 和 ◆ 链接，以及 `A` 键。审计页面（`/audit?node=<id>` 或 `/audit?stream=<case>/<n>`，来自查看器自身的来源）显示在实时页面之上的覆盖层中，是一个带 `sandbox="allow-scripts allow-same-origin allow-downloads"` 的同源 `<iframe>`（即工作台 iframe 自身的权限再加上下载，使审计页面的 3D 视图在外层 iframe 允许下载时能够保存 PNG；仍然不允许弹出窗口、顶层导航和表单）。在工作台中，其 iframe 不允许下载，3D 视图的 **保存 PNG** 以 `os-optics.download` 交给工作台（见上文“经由工作台保存文件”）：

- **实时页面从不离开。** 它的文档不会卸载，工作台的 iframe 也不会重新加载，因此选择、镜头、自动选择、已打开的树和自带示例都保持不变。它的事件流和工作台对页面的认证也都保持：工作台不会看到新的 `load`，也不需要重新质询。
- **返回。** 审计页面在其顶栏开头显示 **← 返回实时视图**（英文为 `← Back to Live`），`Esc` 的作用相同。两者都通过同源调用关闭覆盖层，焦点回到打开它的链接。在审计页面启动之前（或无法启动时），覆盖层显示自己的顶栏，带有同样的返回按钮，`Esc` 在那里同样有效。无论键盘焦点在哪里，`Esc` 都会关闭覆盖层：实时页面、审计页面、其 3D 视图，以及覆盖层中显示的错误响应。
- **主题和语言。** 覆盖层在首次绘制之前就采用实时页面的主题和语言（它是被嵌入的页面，`prefs.js` 把它交给宿主控制，而它的宿主就是实时页面）。工作台更改主题或语言时，覆盖层就地跟随。
- **边距。** 覆盖层保持在工作台的边距之内（`--os-optics-inset-*`）。
- **不离开页面。** 不弹出窗口，不使用 `allow-popups`，不打开系统浏览器，URL 中也没有任何密钥：覆盖层的 URL 只含节点 ID 或尝试编号。只打开同源的 `/audit` URL。嵌入时 Inspect 链接不带 `target`，任何方式的点击都不会请求新窗口。指向其他网站的链接（品牌角的 GitHub 和网站链接）在嵌入时不显示。
- **桥接脚本在覆盖层内不工作。** 覆盖层的父页面是实时页面而不是工作台，因此桥接脚本不在那里运行，工作台也从不与该 iframe 通信。
- **工作台切换选择。** 指定节点、尝试、案例或自动选择的 `select` 消息会关闭覆盖层；仅带焦点上下文（分支、工作目录）的消息不会。
- **示例。** 工作台显示的自带示例（`os-optics.example.show`）会关闭覆盖层。示例的“返回你的项目”保持不变。
- **适应工作台的尺寸。** iframe 宽度不超过 960 px 时，审计页面为单栏：顶栏、徽标和数值换行，而不是撑宽页面；3D 视图占据覆盖层在场景自身的标题栏和页脚之外剩下的高度（至少是其宽度的 16:9 画面，其余内容随页面滚动）。几何预览的提示以页面语言的句子显示，其代码保留在每条提示的悬停提示和 `data-code` 中。

独立打开的实时页面（单独的浏览器标签页）保留在新标签页打开的链接；在那里按 `A` 会打开同样的覆盖层。单独打开的审计页面（新标签页或直接访问 URL）没有返回按钮，其 `Esc` 仍回到实时页面（`/`）。

脚本及其样式都是服务器提供的文件（`/assets/live-inspect.js`、`/assets/live-inspect.css`）。页面 CSP（`script-src 'self'; style-src 'self'; frame-src 'self'`）没有内联例外。
