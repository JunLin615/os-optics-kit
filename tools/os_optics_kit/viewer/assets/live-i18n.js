/* OS Optics Live: the page's words in English and Simplified Chinese.
 *
 * LT(text, vars) gives the page's English text in the current language: the English is the key (so a missing
 * entry shows English, never a key), and {name} placeholders take vars. LT.word(w) translates a single status or
 * phase word that may come from the engine or the hub ("trace", "failed"), and leaves an unknown one as it is.
 * The language comes from prefs.js (the host workbench when embedded, else the user's stored choice, else the
 * system); LT.onChange(fn) hears a switch, which the page applies in place (no reload: the camera, the case on
 * air and every open panel stay as they are).
 *
 * Kept in English whatever the language: optical abbreviations (RMS, EFL, NA, F/#, MTF), units, version ids
 * (v3, a12), node ids, case titles (the Project's own words) and agent names.
 */
(function () {
  'use strict';
  var ZH = {
    // the deck and the top bar
    'commands': '命令', 'activity': '活动', 'rate': '速率', 'rec/s': '记录/秒', 'ev/s': '事件/秒',
    'TREE': '设计树', 'AUTO': '自动', 'LIVE': '实时', 'DIRECT': '运镜',
    'Design tree': '设计树', 'Automatic selection (Escape)': '自动选择（Esc）', 'Camera direction (D)': '镜头运镜（D）',
    'HOLD VIEW': '保持视角', 'Hold this view (H)': '保持当前视角（H）',
    'Design cases': '设计案例', 'Solutions': '方案', 'Seats': '工位', 'Results': '结果',
    'Earlier design cases': '早期设计案例', 'Earlier design cases: inactive, kept as history': '早期设计案例：已不活跃，保留为历史',
    'Earlier {n}': '早期 {n}',
    'Language': '语言', 'English': 'English', '中文': '中文',
    // counters
    'running': '进行中', 'in progress': '进行中', 'runs done': '已完成运行', 'targets met': '已达标目标', 'met': '达标',
    'power targets met': '已登记功率目标达标',
    'Cases with power targets only': '仅设功率目标的方案数',
    'The targets cover power only. Image quality and stray light are separate checks.': '目标只包含功率。像质与杂散光需另行评估。',
    '{n} targets undecided': '有 {n} 项目标尚未判定',
    'Observation plane': '观测面', 'Face plane': '正对平面', 'View back': '看背面',
    'Look at the plane origin from +N': '从 +N 一侧看向平面原点',
    'Look at the plane origin from −N': '从 −N 一侧看向平面原点',
    'Non-absorbing': '非吸收面', 'Absorbing': '吸收面', 'Observation': '观测面', 'Declared target': '已登记目标面',
    'Auto · {id}': '自动 · {id}', 'Overview · {n} planes': '总览 · {n} 个面', '{n} target planes': '{n} 个目标面',
    'Choose a plane to locate its preview markers.': '请选择一个面定位预览光点。',
    'Plane {id} unavailable in this scene': '本场景没有观测面 {id}',
    'Received power': '接收功率', 'Received power incomplete or unknown': '接收功率记录不完整或未知',
    '{counted} of {all} sampled crossings counted': '共 {all} 条采样交点记录，计入 {counted} 条',
    'Sampled crossing counts unavailable': '无采样交点统计',
    'Plot {n} counted crossings': '显示计入交点 · {n} 条',
    'Crossing positions unavailable': '暂无可用的交点位置',
    'Pink dots show positions. Records can overlap.': '粉色点标记交点位置，多条记录可重合。',
    'Geometry preview': '几何预览', '{n} preview markers': '{n} 个预览光点', 'No preview markers': '无预览光点',
    'Plane origin': '平面原点', 'Normal': '法向', 'Preview centre': '预览光点中心',
    'Markers only guide the view. A preview can omit arriving light.': '光点仅供取景。抵达该面的光线可能未收录在预览中。',
    'Wavelengths, passes and branches can share a launch sample.': '不同谱线、穿越和分支可能共用同一发射样本。',
    'Preview paths': '预览光路', 'Entire scene': '完整场景', 'Paths to this plane': '抵达此面的光路',
    'Hide other planes': '隐藏其他观测面',
    'Mirror sides and coatings': '反射侧与镀膜', 'Component': '部件', 'Surface or facet group': '表面或面组',
    'Member or array cell': '成员或阵列单元', 'Default': '默认', 'No coating specified': '未指定镀膜',
    'Incidence in medium': '入射介质中的入射角', 'Air-equivalent incidence': '空气等效入射角',
    'Wavelength-dependent R/T': 'R/T 随波长变化', 'Wavelength- and angle-dependent R/T': 'R/T 随波长和入射角变化',
    'Declared power fractions': '声明的反射率 R 与透射率 T',
    'Front (+normal)': '正面（法向侧）', 'Back (−normal)': '背面（负法向侧）',
    'Inside': '内侧', 'Outside': '外侧', 'Both sides': '双面', 'Back coating': '背面镀层',
    'Facet group {n}': '面组 {n}',
    'Reflected power depends on the incident light and the coating.': '反射功率取决于入射光和镀膜。',
    'Computation finished': '计算完成', 'Computation partly finished': '计算部分完成', 'no acceptance target set': '未设验收目标',
    'Earlier run finished': '此前计算完成', 'Earlier run partly finished': '此前计算部分完成',
    "Outside the model's scope": '超出模型适用范围', 'Engine status: undetermined': '引擎状态：待定', 'More': '更多',
    'Part of this result is outside what the optical model covers. The light paths are still shown.':
      '这一结果的部分内容超出光学模型的适用范围，光路仍照常显示。',
    'The Engine left some quantities undetermined. Targets are judged separately.': '引擎未能确定部分物理量，目标达标情况另行判定。',
    'paths': '光路',
    '{n} paths': '{n} 条光路',
    // statuses and result words
    'starting': '启动中', 'start': '启动', 'quiet': '静默', 'done': '完成', 'finishing': '收尾中', 'history': '历史',
    'failed': '失败', 'stopped': '已停止', 'cancelled': '已取消', 'lost': '已丢失', 'superseded': '已被取代',
    'finished': '已完成', 'pending': '待验证', 'replaced': '已被替换', 'not current': '非当前', 'other input': '输入不同',
    'no result': '无结果', 'analysis done': '分析完成', 'result {w}': '结果{w}', 'idle': '空闲', '+{n} idle': '另 {n} 条空闲', 'fold idle': '收起空闲项',
    'Show the most active seats only': '只显示最活跃的工位', 'local': '本地',
    'another run is in its run directory now': '其运行目录中现在是另一次运行',
    'its run failed the integrity or freshness check': '其运行未通过完整性或时效性检查',
    'the run directory holds a run of other Project content': '运行目录中的运行来自不同的工程内容',
    'it recorded no result': '它没有记录结果',
    // why a finished attempt's beam is missing, and how to get it back (live-panels.js resultHelp, helpBox)
    'This result is still being checked. Its beam appears once it passes.': '结果仍在校验，通过后会显示光束。',
    "Another run has taken this run's folder, so its beam is not shown.": '另一次运行占用了此次运行的目录，因此不显示光束。',
    "This run's folder has been deleted or moved, so its beam is not shown.": '此次运行的目录已被删除或移动，因此不显示光束。',
    'The old result did not pass the current check, so its beam is not shown.': '旧结果未通过当前校验，因此不显示光束。',
    'The run folder holds a run of a different Project, so its beam is not shown.': '运行目录中是另一个工程的运行，因此不显示光束。',
    '{help} Reason: {reason}.': '{help}原因：{reason}。', ', ': '，',
    'the Engine has changed since the run': '计算引擎已更新',
    'the catalog has changed since the run': '器件目录已更新',
    'the optical inputs no longer match the run': '光学输入与该次运行不一致',
    'the targets no longer match the run': '目标与该次运行不一致',
    'the Project no longer matches the run': '工程与该次运行不一致',
    'the configurations no longer match the run': '配置与该次运行不一致',
    'the run does not include this configuration': '该次运行不包含此配置',
    'the Project does not pass the current Engine check': '工程未通过当前引擎的检查',
    'the recorded file is not an OS Optics Project': '记录的文件不是 OS Optics 工程',
    'its Project file is missing': '工程文件缺失',
    'the run files are damaged or were changed': '运行文件已损坏或被改动',
    'the run files cannot be read': '无法读取运行文件',
    'the run folder is missing': '运行目录缺失',
    'the run files are incomplete': '运行文件不完整',
    'Recompute to see the beam and make a figure. Run this command in a terminal or give it to your assistant. It makes a new run and keeps this record.':
      '重新计算后可查看光束并制图。请在终端运行此命令，或把它交给助手。它会生成新的运行，并保留此记录。',
    'Run {a} of the same version has a current result.': '同一版本的运行 {a} 已有当前结果。',
    'Correct the Project, then run it again.': '请先修正工程，再重新运行。',
    'Its recorded Project is no longer available. Run the design again from your Project file.':
      '记录的工程文件已不存在，请用你的工程文件重新运行此设计。',
    'Copy command': '复制命令', 'Copied': '已复制', 'Press Ctrl+C to copy': '按 Ctrl+C 复制',
    // the recomputation of such an attempt: by the workbench (embed-bridge.js), and the new run it makes
    'Recompute to see the beam and make a figure: in the app, or with this command in a terminal or from your assistant. It makes a new run and keeps this record.':
      '重新计算后可查看光束并制图：可在应用中进行，也可在终端运行此命令或把它交给助手。它会生成新的运行，并保留此记录。',
    'Recompute in the app': '在应用中重新计算', 'Show {a}': '查看 {a}',
    'Recomputing as {a}. This record stays as it is.': '正在以 {a} 重新计算，此记录保持不变。',
    'Recomputed as {a}: its result is being checked. This record stays as it is.': '已重新计算为 {a}，结果正在校验，此记录保持不变。',
    'The recomputation {a} has no current result either.': '重新计算的 {a} 同样没有当前结果。',
    'Asking the app to recompute…': '正在请应用重新计算…',
    'Confirm the recomputation in the app to start it.': '请在应用中确认重新计算以开始。',
    'The app is recomputing. The new run appears here when it starts; this record stays as it is.':
      '应用正在重新计算。新运行开始后会显示在这里，此记录保持不变。',
    'The app has finished recomputing.': '应用已完成重新计算。',
    'The recomputation failed in the app. This record stays as it is: try again, or copy the command.':
      '应用中的重新计算失败。此记录保持不变：可重试，或复制命令。',
    'The app did not answer. Copy the command instead.': '应用没有响应，请改为复制命令。',
    'The connection to the app was reset; it may still be recomputing. Check before pressing again.': '与应用的连接已重置，它可能仍在重新计算。再次按下之前请先确认。',
    'The app said it started, but no new run has appeared. Try again, or copy the command.':
      '应用表示已开始，但没有出现新的运行。可重试，或复制命令。',
    'The app could not be asked. Copy the command instead.': '无法向应用发出请求，请改为复制命令。',
    'The app did not start the recomputation. Copy the command instead.': '应用没有开始重新计算，请改为复制命令。',
    'The app may not write to this workspace, so it cannot start a new run here. Copy the command and run it where the workspace can be written.':
      '应用无权写入此工作区，因此无法在这里开始新运行。请复制命令，在可写入此工作区的环境中运行。',
    'The app is busy with another run. Try again when it is done, or copy the command.': '应用正在进行另一次运行。完成后可重试，或复制命令。',
    'The recomputation was not started.': '重新计算未开始。',
    'The app has no Kit to run it with. Copy the command instead.': '应用中没有可用的 Kit，请改为复制命令。',
    'an analysis of this version: it wrote no run to show': '对该版本的一次分析：不产生可显示的运行',
    '{n} run in progress': '{n} 次运行进行中', '{n} runs in progress': '{n} 次运行进行中',
    'agent: {who}': '智能体：{who}', 'agents: {who}': '智能体：{who}',
    // scope: what the workbench shows (live.js "scope"): the current requirement or the whole workspace, and the
    // filter "This conversation only"
    'No live run yet. Start one with this command and it appears here:': '还没有实时运行。用此命令启动后会显示在这里：',
    "Waiting for this requirement's first visualization": '正在等待本需求的首次可视化',
    "Waiting for this conversation's first visualization": '正在等待本对话的首次可视化',
    'It appears here as soon as a run is published for this requirement. Results of other requirements in this workspace are put away: choose "Whole workspace" to see them.':
      '有运行为本需求发布后，结果会立即显示在这里。此工作区中其他需求的结果已收起，选择“整个工作区”即可查看。',
    'It appears here as soon as this conversation publishes a run. Results of other conversations in this workspace are put away: choose "Whole workspace" to see them.':
      '本对话发布运行后，结果会立即显示在这里。此工作区中其他对话的结果已收起，选择“整个工作区”即可查看。',
    'This conversation has not run anything for this requirement yet': '本对话还没有为本需求运行过任何内容',
    'Other conversations have. Turn off "This conversation only" to see their results.':
      '其他对话已有结果。关闭“只看本对话”即可查看。',
    'What the page shows': '显示范围',
    'Current requirement': '当前需求', 'Whole workspace': '整个工作区', 'This conversation only': '只看本对话',
    'Only the runs of the requirement this conversation works on': '只显示当前对话所做需求的运行',
    'This conversation has no requirement yet: only its own runs': '当前对话还没有需求：只显示它自己的运行',
    'Every requirement of this workspace': '此工作区的全部需求',
    '{n} case of other requirements is put away': '已收起其他需求的 {n} 个案例',
    '{n} cases of other requirements are put away': '已收起其他需求的 {n} 个案例',
    '{n} case of other conversations is put away': '已收起其他对话的 {n} 个案例',
    '{n} cases of other conversations are put away': '已收起其他对话的 {n} 个案例',
    'No conversation is open here, so there is nothing to narrow the list to': '这里没有打开的对话，无法只看某个对话',
    'This conversation has no requirement yet, so the page already lists its own runs only':
      '当前对话还没有需求，页面已经只列出它自己的运行',
    'Listing only what this conversation ran. Press to list everything again': '当前只列出本对话运行的内容，再按一次可列出全部',
    'List only what this conversation ran': '只列出本对话运行的内容',
    'From another conversation': '来自其他对话', 'Not linked to a conversation': '未关联到对话',
    'earlier conversation': '早先的对话',
    'later conversation': '之后的对话',
    'From another requirement': '来自其他需求', 'Not linked to a requirement': '未关联到需求', 'another requirement': '其他需求',
    'History': '历史记录', 'History (read-only)': '历史记录（只读）', 'Untitled requirement': '未命名需求',
    'REFERENCE': '参考',
    'Reference result, not this requirement': '参考结果，不属于本需求',
    "Reference result, not this conversation's": '参考结果，不属于本对话',
    'Published for another requirement in this workspace. It is not evidence for this requirement.':
      '为此工作区中的其他需求发布，不能作为本需求的证据。',
    'Recorded without a requirement (the history of this workspace). It is not evidence for this requirement.':
      '未归入任何需求（此工作区的历史记录），不能作为本需求的证据。',
    "Published by another conversation in this workspace. It is not evidence for this conversation's work.":
      '由此工作区中的其他对话发布，不能作为本对话工作的证据。',
    "Published outside any conversation. It is not evidence for this conversation's work.":
      '在任何对话之外发布，不能作为本对话工作的证据。',
    'Back to this requirement': '返回本需求', 'Back to this conversation': '返回本对话',
    // solutions: the tabs and seats (live.js "groups"), a solution's files in the version tree
    'In progress': '进行中', 'Abandoned': '已放弃', 'Chosen': '已选定', 'IN PROGRESS': '进行中',
    '{n} files': '{n} 个文件', 'Files and version history of {title}': '{title} 的文件与版本历史',
    'Files of this solution': '此方案的文件',
    // the whole workspace: one card per requirement (live.js "requirements", live-panels.js Requirements)
    'Requirements of this workspace': '此工作区的需求', 'All requirements': '全部需求',
    'Back to the requirements of this workspace': '返回此工作区的需求列表',
    '{n} requirement': '{n} 个需求', '{n} requirements': '{n} 个需求',
    '{n} solution': '{n} 个方案', '{n} solutions': '{n} 个方案',
    '{n} milestone': '{n} 个里程碑', '{n} milestones': '{n} 个里程碑',
    '{n} run': '{n} 次运行', '{n} runs': '{n} 次运行',
    '+{n} more solution': '另有 {n} 个方案', '+{n} more solutions': '另有 {n} 个方案', 'No solution yet': '还没有方案',
    'Last activity {when}': '最近活动：{when}', 'just now': '刚刚', '{n} min ago': '{n} 分钟前', '{n} h ago': '{n} 小时前',
    '{n} d ago': '{n} 天前', 'Open': '打开',
    'Runs and nodes recorded in this workspace without a requirement.': '此工作区中未归入任何需求的运行和节点。',
    'This conversation has not worked on a requirement of this workspace yet. Turn off "This conversation only" to see them all.':
      '本对话还没有在此工作区的任何需求上工作过。关闭“只看本对话”即可查看全部。',
    'This workspace has no requirement yet.': '此工作区还没有需求。',
    // the stage note
    'no longer in the channel': '已不在频道中', 'its Project cannot be shown': '其工程无法显示',
    'its run cannot be shown': '其运行无法显示', 'its Project is no longer available': '其工程文件已不存在', 'no view yet': '尚无视图',
    "showing {v}'s bench": '显示 {v} 的光学平台', "showing its case's bench": '显示该案例的光学平台',
    'showing the home bench': '显示默认光学平台',
    'The 3D view needs WebGL, which this browser or graphics driver does not provide. Results and the design tree still update; turn on hardware acceleration or update the graphics driver to see the optical system.':
      '3D 视图需要 WebGL，但当前浏览器或显卡驱动不支持。结果和设计树仍会更新；开启硬件加速或更新显卡驱动后即可看到光学系统。',
    'Connection to the Viewer lost. Reconnecting…': '与查看器的连接已断开，正在重新连接…',
    // edits
    'moved': '已移动', 'selection': '所选元件', 'radius': '半径', 'thickness': '厚度', 'value': '数值',
    // version tree and history
    'Version history of {title}': '{title} 的版本历史', 'Versions of {title}': '{title} 的版本',
    '{n} version': '{n} 个版本', '{n} versions': '{n} 个版本', 'current {v}': '当前 {v}', 'no version': '无版本',
    'No versions yet': '尚无版本', 'earlier kit: no versions': '旧版工具包：无版本', 'unversioned': '未建版本',
    'CURRENT': '当前', 'ON AIR': '直播中', 'earlier': '早期', 'Audit {what}': '审核 {what}',
    'Design-tree node {id}': '设计树节点 {id}', 'Design-tree node {id} of {what}': '{what} 的设计树节点 {id}',
    // design tree
    'Design-tree nodes': '设计树节点', 'No nodes yet': '尚无节点', 'Inspect node {id}': '检查节点 {id}',
    'Resolving render source…': '正在解析渲染来源…', 'This node cannot be read now.': '此节点暂时无法读取。',
    'Shown as {what}': '显示为 {what}',
    'Committed by {who}': '提交者：{who}', 'this conversation': '本对话', 'another conversation': '其他对话',
    'No recorded conversation': '无记录的对话',
    // the render sources the tree reports (tree_source.py _project_label)
    'computed run': '计算运行', 'archived evidence': '存档证据',
    'Project geometry preview (not a computed result)': '项目几何预览（非计算结果）',
    '{n} linked attempt': '{n} 次关联尝试', '{n} linked attempts': '{n} 次关联尝试',
    'Inspect ↗': '检查 ↗', 'Inspect': '检查',
    '{n} node': '{n} 个节点', '{n} nodes': '{n} 个节点', 'run {state}': '运行{state}', 'Audit attempt {key} ({status})': '审核尝试 {key}（{status}）',
    // command verbs and short marks
    'run': '运行', 'edit': '编辑', 'result': '结果', 'fail': '失败', 'stop': '停止', 'sup': '取代', 'late': '延迟',
    // an agent's commands and scripts (live.provider), the pulse between calls (D7) and the 04 history strip
    'cmd': '命令', 'script': '脚本', 'assistant': '助手', 'last call': '上次调用',
    'last call {n} s ago': '上次调用 {n} 秒前', 'last call {n} min ago': '上次调用 {n} 分钟前', 'last call {n} h ago': '上次调用 {n} 小时前',
    '{n} evaluation': '{n} 次评估', '{n} evaluations': '{n} 次评估',
    'best {met}/{total}': '最佳 {met}/{total}', 'best merit {m}': '最佳评价值 {m}', 'targets not assessed': '目标未评估',
    'Session history': '会话历史', '0 – {d}': '0 – {d}', '0 – {d} · idle {i}': '0 – {d} · 空闲 {i}', 'Session history: {n} events over {d}': '会话历史：{d} 内 {n} 个事件',
    '{met}/{total} targets met': '{met}/{total} 个目标达标', 'run {v}': '运行 {v}', 'node of {v}': '{v} 的节点',
    'milestone': '里程碑', 'delivery': '交付', 'solution {s} started': '方案 {s} 开始', 'requirement chosen': '选定需求',
    'best so far: {p}% of targets met': '目前最佳：{p}% 目标达标', 'no calls for {d}': '{d} 无调用',
    '{n} events': '{n} 个事件',
    'Switch to Chinese': '切换到中文', 'Switch to English': '切换到英文',
    'Appearance': '外观', 'System': '跟随系统', 'Light': '浅色', 'Dark': '深色',
    // the compact settings menu of a narrow window (live-settings.js)
    'Settings': '设置', 'Settings: appearance and language': '设置：外观与语言',
    // engine phases and execution outcomes (single words from the run)
    'lower': '编译', 'trace': '光线追迹', 'evaluate': '评估', 'load': '加载', 'write': '写入', 'save': '保存',
    'optimize': '优化', 'analyze': '分析', 'completed': '已完成', 'complete': '完成', 'succeeded': '成功',
    'partial': '部分完成', 'timeout': '超时',
    // ---- the design tree, summary first (live-tree.js): requirement, solutions, milestones. One block, kept together.
    // The words it shares with the page have their one entry above: 'History', 'Current requirement', 'Whole workspace',
    // 'Untitled requirement', 'This conversation only', 'In progress', 'Abandoned', 'Chosen', '{n} solution(s)',
    // '{n} milestone(s)', 'Last activity {when}'.
    'Designs saved in this workspace before requirements were recorded.': '此工作区在记录需求之前保存的设计。',
    'Chosen: {name}': '已选定：{name}',
    'In progress · {n} run': '进行中 · {n} 次运行', 'In progress · {n} runs': '进行中 · {n} 次运行',
    'from {label}': '从 {label} 分出', 'Reason: {reason}': '原因：{reason}',
    'target met': '目标达标', 'target not met': '目标未达标', '+{n} more': '另 {n} 项',
    'Not part of a solution: {n} node': '未归入方案：{n} 个节点', 'Not part of a solution: {n} nodes': '未归入方案：{n} 个节点',
    'Show {n} earlier node': '显示更早的 {n} 个节点', 'Show {n} earlier nodes': '显示更早的 {n} 个节点',
    '{n} earlier node is not listed here': '更早的 {n} 个节点未在此列出',
    '{n} earlier nodes are not listed here': '更早的 {n} 个节点未在此列出',
    'Milestone': '里程碑', 'Delivered': '已交付', 'automatic record': '自动记录',
    'this conversation and {n} more': '本对话及另外 {n} 个对话', '{n} conversation': '{n} 个对话', '{n} conversations': '{n} 个对话',
    'Show every conversation': '显示全部对话', 'Show the whole workspace': '查看整个工作区',
    'This conversation has written no node here yet. The other conversations of this requirement have.':
      '本对话还没有在这里写入节点，此需求的其他对话写入过。',
    'This requirement has no node yet. A node appears when a run finishes with a result, or when the assistant saves a milestone.':
      '此需求还没有节点。运行得到结果后，或助手保存里程碑时，会出现节点。',
    'This conversation has written no node yet. A node appears when a run finishes with a result, or when the assistant saves a milestone.':
      '本对话还没有写入节点。运行得到结果后，或助手保存里程碑时，会出现节点。',
    'No requirement of this workspace has a node yet.': '此工作区的需求都还没有节点。',
    'Show all': '显示全部', 'Show less': '收起',
    'Solution: {name}': '方案：{name}', 'Not part of a solution': '未归入方案',
    'Recorded automatically when a run finished': '运行完成时自动记录', 'Saved on purpose': '主动保存', 'Full id': '完整编号',
    // ---- end of the design tree's block
    // a bundled example on show (live.js "example")
    'Example': '示例', 'EXAMPLE': '示例', 'Back to your project': '返回你的项目',
    'Loading the example…': '正在加载示例…', 'The example could not be shown.': '无法显示此示例。',
    'A read-only example that comes with OS Optics. It is not part of your project, and nothing is saved.':
      'OS Optics 自带的只读示例。它不属于你的项目，也不会保存任何内容。',
    '{met} of {n} targets met': '{n} 个目标中 {met} 个达标'
  };
  var listeners = [];
  function lang() {
    var P = window.OSOPrefs;
    return P && P.locale.resolved() === 'zh-CN' ? 'zh-CN' : 'en';
  }
  function fill(s, vars) {
    if (!vars) return s;
    return s.replace(/\{(\w+)\}/g, function (m, k) { return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m; });
  }
  function LT(text, vars) {
    var s = lang() === 'zh-CN' && Object.prototype.hasOwnProperty.call(ZH, text) ? ZH[text] : text;
    return fill(s, vars);
  }
  LT.lang = lang;
  LT.word = function (w) {
    var s = String(w === undefined || w === null ? '' : w);
    if (lang() !== 'zh-CN') return s;
    var k = s.toLowerCase();
    return Object.prototype.hasOwnProperty.call(ZH, k) ? ZH[k] : s;
  };
  LT.has = function (text) { return Object.prototype.hasOwnProperty.call(ZH, text); };
  LT.onChange = function (fn) { if (typeof fn === 'function') listeners.push(fn); };
  // the page's static words: data-i18n (text), data-i18n-title, data-i18n-aria (aria-label)
  LT.applyStatic = function (scope) {
    var rootEl = scope || document;
    var nodes = rootEl.querySelectorAll('[data-i18n],[data-i18n-title],[data-i18n-aria]');
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i], k;
      if ((k = n.getAttribute('data-i18n'))) n.textContent = LT(k);
      if ((k = n.getAttribute('data-i18n-title'))) n.title = LT(k);
      if ((k = n.getAttribute('data-i18n-aria'))) n.setAttribute('aria-label', LT(k));
    }
    document.title = lang() === 'zh-CN' ? 'OS Optics 实时' : 'OS Optics Live';
  };
  window.LT = LT;
  if (window.OSOPrefs) {
    window.OSOPrefs.onChange(function (kind) {
      if (kind !== 'locale') return;
      LT.applyStatic();
      for (var i = 0; i < listeners.length; i++) { try { listeners[i](lang()); } catch (e) { /* a listener's error */ } }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { LT.applyStatic(); });
  else LT.applyStatic();
})();
