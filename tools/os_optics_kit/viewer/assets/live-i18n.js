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
    'Design cases': '设计案例', 'Seats': '工位', 'Results': '结果',
    'Earlier design cases': '早期设计案例', 'Earlier design cases: inactive, kept as history': '早期设计案例：已不活跃，保留为历史',
    'Earlier {n}': '早期 {n}',
    'Language': '语言', 'English': 'English', '中文': '中文',
    // counters
    'running': '运行中', 'runs done': '已完成运行', 'targets met': '已达标目标', 'met': '达标', 'paths': '光路',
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
    'an analysis of this version: it wrote no run to show': '对该版本的一次分析：不产生可显示的运行',
    '{n} branches running': '{n} 个分支运行中',
    'agent: {who}': '智能体：{who}', 'agents: {who}': '智能体：{who}',
    // scope: the conversation the workbench shows (live.js "scope")
    "Waiting for this design's first visualization": '正在等待本设计的首次可视化',
    'It appears here as soon as this conversation publishes a run. Results of other conversations in this workspace are put away: choose "Whole workspace" to see them.':
      '本对话发布运行后，结果会立即显示在这里。此工作区中其他对话的结果已收起，选择“整个工作区”即可查看。',
    // the scope control and what a scope puts away
    'What the page shows': '显示范围',
    'Only the cases of the design this conversation works on': '只显示当前对话所做设计的案例',
    'Only the cases this conversation published': '只显示当前对话发布的案例',
    'Every design of this workspace, read-only': '此工作区的全部设计（只读）',
    '{n} case of other designs is put away': '已收起其他设计的 {n} 个案例',
    '{n} cases of other designs are put away': '已收起其他设计的 {n} 个案例',
    'Show the whole workspace': '查看整个工作区',
    'This design has no saved milestone yet. A node appears when the assistant commits one (a baseline, an accepted change, the delivered design); runs and analyses show under the tabs without one.':
      '本设计还没有保存的里程碑。助手提交里程碑（基线、采纳的修改、交付的设计）时才会出现节点；运行和分析不需要节点，仍显示在上方标签中。',
    'This conversation has committed no milestone yet. A node appears when the assistant commits one (a baseline, an accepted change, the delivered design); runs and analyses show under the tabs without one.':
      '本对话还没有提交里程碑。助手提交里程碑（基线、采纳的修改、交付的设计）时才会出现节点；运行和分析不需要节点，仍显示在上方标签中。',
    'No design of this workspace has a saved milestone yet.': '此工作区的设计都还没有保存的里程碑。',
    'From another conversation': '来自其他对话', 'Not linked to a conversation': '未关联到对话',
    'earlier conversation': '早先的对话',
    'later conversation': '之后的对话',
    'Reference result, not this design': '参考结果，并非本设计', 'REFERENCE': '参考',
    'Published by another conversation in this workspace. It is not evidence for this design.':
      '由此工作区中的其他对话发布，不能作为本设计的证据。',
    'Published outside any conversation. It is not evidence for this design.': '在任何对话之外发布，不能作为本设计的证据。',
    'Back to this design': '返回本设计',
    // scope: the design the workbench shows (design-scope) and the design tree's scopes
    'Current design': '当前设计', 'This conversation': '当前对话', 'Whole workspace': '整个工作区',
    'History (read-only)': '历史记录（只读）', 'read-only': '只读', 'Untitled design': '未命名设计',
    'From another design': '来自其他设计', 'Not linked to a design': '未关联到设计', 'another design': '其他设计',
    'It appears here as soon as this design publishes a run. Results of other designs in this workspace are put away: choose "Whole workspace" to see them.':
      '本设计发布运行后，结果会立即显示在这里。此工作区中其他设计的结果已收起，选择“整个工作区”即可查看。',
    'Published by another design in this workspace. It is not evidence for this design.':
      '由此工作区中的其他设计发布，不能作为本设计的证据。',
    'Published outside any design (workspace history). It is not evidence for this design.':
      '在任何设计之外发布（工作区历史记录），不能作为本设计的证据。',
    // the stage note
    'no longer in the channel': '已不在频道中', 'its Project cannot be shown': '其工程无法显示', 'no view yet': '尚无视图',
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
    'CURRENT': '当前', 'RUNNING': '运行中', 'ON AIR': '直播中', 'earlier': '早期', 'Audit {what}': '审核 {what}',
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
    'Inspect ↗': '检查 ↗', 'Inspect': '检查', '{n} branch': '{n} 个分支', '{n} branches': '{n} 个分支',
    '{n} node': '{n} 个节点', '{n} nodes': '{n} 个节点', 'run {state}': '运行{state}', 'Audit attempt {key} ({status})': '审核尝试 {key}（{status}）',
    // command verbs and short marks
    'run': '运行', 'edit': '编辑', 'result': '结果', 'fail': '失败', 'stop': '停止', 'sup': '取代', 'late': '延迟',
    'Switch to Chinese': '切换到中文', 'Switch to English': '切换到英文',
    'Appearance': '外观', 'System': '跟随系统', 'Light': '浅色', 'Dark': '深色',
    // the compact settings menu of a narrow window (live-settings.js)
    'Settings': '设置', 'Settings: appearance and language': '设置：外观与语言',
    // engine phases and execution outcomes (single words from the run)
    'lower': '编译', 'trace': '光线追迹', 'evaluate': '评估', 'load': '加载', 'write': '写入', 'save': '保存',
    'optimize': '优化', 'analyze': '分析', 'completed': '已完成', 'complete': '完成', 'succeeded': '成功',
    'partial': '部分完成', 'timeout': '超时',
    // ---- the design tree, summary first (live-tree.js): requirement, solutions, milestones. One block, kept together.
    'History': '历史记录', 'Designs saved in this workspace before requirements were recorded.': '此工作区在记录需求之前保存的设计。',
    'Current requirement': '当前需求', 'Untitled requirement': '未命名需求',
    '{n} solution': '{n} 个方案', '{n} solutions': '{n} 个方案', '{n} milestone': '{n} 个里程碑', '{n} milestones': '{n} 个里程碑',
    'Chosen: {name}': '已选定：{name}', 'In progress': '进行中', 'Abandoned': '已放弃', 'Chosen': '已选定',
    'In progress · {n} run': '进行中 · {n} 次运行', 'In progress · {n} runs': '进行中 · {n} 次运行',
    'from {label}': '从 {label} 分出', 'Last activity {when}': '最近活动：{when}', 'Reason: {reason}': '原因：{reason}',
    'target met': '目标达标', 'target not met': '目标未达标', '+{n} more': '另 {n} 项',
    'Not part of a solution: {n} node': '未归入方案：{n} 个节点', 'Not part of a solution: {n} nodes': '未归入方案：{n} 个节点',
    'Show {n} earlier node': '显示更早的 {n} 个节点', 'Show {n} earlier nodes': '显示更早的 {n} 个节点',
    '{n} earlier node is not listed here': '更早的 {n} 个节点未在此列出',
    '{n} earlier nodes are not listed here': '更早的 {n} 个节点未在此列出',
    'Milestone': '里程碑', 'Delivered': '已交付', 'automatic record': '自动记录',
    'this conversation and {n} more': '本对话及另外 {n} 个对话', '{n} conversation': '{n} 个对话', '{n} conversations': '{n} 个对话',
    'This conversation only': '只看本对话', 'Show every conversation': '显示全部对话',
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
