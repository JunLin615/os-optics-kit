/* The editor only holds a prepared snapshot, its layout and undo history.
 * SVG and PNG generation lives in figure-render.js, also used headlessly. */
(function (scope) {
  'use strict';
  const state = scope.OSOFigureState, render = scope.OSOFigureRender;
  const $ = id => document.getElementById(id);
  const art = $('artboard'), viewport = $('viewport');
  const words = {
    refresh:['Apply layout to new result','套用到新结果'], noUpdate:['No new result yet','当前没有新的计算结果'],
    studio:['Figure studio','制图工作台'], back:['Back to the optical path','返回光路'], close:['Close','关闭'],
    open:['Open data','打开数据'], png:['Export PNG','导出 PNG'], svg:['Export SVG','导出 SVG'],
    copySvg:['Copy SVG source','复制 SVG 源码'], source:['SVG source','SVG 源码'], copy:['Copy','复制'],
    copyHint:['Use Ctrl+C or ⌘C','请按 Ctrl+C 或 ⌘C 复制'], copied:['Copied','已复制'],
    undo:['Undo','撤销'], redo:['Redo','重做'], reset:['Reset','重置'], fit:['Fit','适应'], in:['Zoom in','放大'],
    out:['Zoom out','缩小'], page:['Output','出图规格'], preset:['Preset','用途'], paper:['Paper','论文插图'],
    article:['Article','图文配图'], video:['Video · 16:9','视频叠图 · 16:9'], resolution:['PNG size','PNG 规格'],
    width:['Column','栏宽'], single:['Single · 90 mm','单栏 · 90 mm'], double:['Double · 180 mm','双栏 · 180 mm'],
    stroke:['Line weight','线宽'], mono:['Monochrome','黑白'], transparent:['Transparent','透明背景'],
    layer:['Layer','导出图层'], full:['Composite','合成图'], optics:['Elements','元件'], rays:['Rays','光线'],
    exportLayers:['Export all layers','导出全部图层'], skipped:['Skipped empty layers: ','已跳过空图层：'],
    separate:['The app did not take a ZIP. Sent as separate PNG files.','应用未接收 ZIP，已改为逐张交给应用保存 PNG。'],
    backdrop:['Preview on','预览底色'], checker:['Checkerboard','棋盘格'], white:['White','白色'], dark:['Dark','深色'],
    path:['Optical path','光路'], plane:['Section','截面'], wave:['Wavelength','波长'], all:['All wavelengths','全部波长'],
    detail:['Enlarge','局部放大'], waist:['Ray intersection','边缘光线交点'], magnify:['Magnification','放大倍率'],
    fields:['Ray groups','光线组'], allFields:['All','全部'], evenly:['Spread','均匀选取'],
    input:['Input length (mm)','入射光长度 (mm)'], fullInput:['Full','完整'],
    arrows:['Direction','方向箭头'], font:['Text size','字号'],
    samples:['Pupil rays','光束采样'], lock:['Lock frame','锁定机位'], notes:['Annotations','标注'],
    annotate:['Labels & key','标注和图例'], scale:['Scale bar','比例尺'], naming:['Naming','元件名称'],
    auto:['Automatic','自动简写'], numbers:['Numbered','分类编号'], ids:['Element IDs','原始名称'],
    off:['None','无'], element:['Element','元件'], label:['Label','标注内容'], resetLabel:['Reset label','恢复本项'],
    align:['Auto place all','全部自动排布'], load:['Load layout','套用版式'], save:['Save layout','保存版式'],
    alert:['Labels may overlap. Drag to adjust.','部分标注较挤，可拖动调整。'],
    hint:['Drag labels to reposition them','拖动标注调整位置'], unknown:['As sampled','按原始采样'],
    sourceOnly:['Geometry only','仅几何轮廓'], objects:['elements','个元件'], groups:['ray groups','组光线'],
    saved:['Download requested','已发起下载'], sent:['Sent to the app for saving','已交给应用保存'],
    denied:['The app could not accept this file.','应用暂时无法接收该文件。'],
    matched:['Matched elements','已匹配元件'], loaded:['Opened','已载入'], working:['Exporting…','正在导出…'],
    invalid:['Please select a valid JSON file.','请选择有效的 JSON 文件。'],
    tooLarge:['The file exceeds 160 MiB.','文件超过 160 MiB。'],
    nameError:['Remove control characters from the label.','请移除标注中的控制字符。'],
    unlabelled:['No labels in this layer.','此图层没有标注。'],
    noData:['Open a traced scene or an optical section to begin.','请打开已有追迹的场景或光学截面。'],
  };
  let locale = 'en', source = '', saveToHost, onClose, noticeTimer, useCurrent;
  let cuts, view, layout, sheet, zoom = 1, item = 0, layer = '', drag = null;
  let uses = {}, undo = [], redo = [], inputTicket = 0, startWeight = null, exporting = false;
  const HOST_SAVE_MS = 1200; // An app takes one file a second.
  const lastPlane = new Map();
  const t = k => words[k][locale.startsWith('zh') ? 1 : 0];

  function notify(value, error = false, ms = error ? 7000 : 2850) {
    const box = $('message');
    clearTimeout(noticeTimer);
    box.dataset.error = String(error);
    box.textContent = value;
    box.hidden = !value;
    if (value) noticeTimer = setTimeout(() => { box.hidden = true; },ms);
  }

  function preferences(prefs) {
    locale = prefs.locale === 'zh-CN' ? 'zh-CN' : 'en';
    document.documentElement.lang = locale;
    document.documentElement.dataset.theme = prefs.theme === 'dark' ? 'dark' : 'light';
    document.title = 'OS Optics · '+t('studio');
    document.querySelectorAll('[data-i]').forEach(el => { el.textContent = t(el.dataset.i); });
    document.querySelectorAll('[data-tip]').forEach(el => {
      el.title = t(el.dataset.tip);
      el.setAttribute('aria-label',el.title);
    });
    $('language').textContent = locale === 'en' ? '中文' : 'EN';
    $('save-svg').textContent = saveToHost ? t('source') : t('svg');
    $('save-svg').title = saveToHost ? t('copySvg') : t('svg');
    $('viewport').setAttribute('aria-label',t('path'));
    if (layout) apply(layout);
  }

  function menu(id, choices, value) {
    const el = $(id);
    el.replaceChildren(...choices.map(([v,label]) => new Option(label,String(v))));
    el.value = String(value);
  }
  function size() {
    if (!sheet) return;
    if ($('page-size').title) {
      $('page-size').textContent = viewport.clientWidth < 395 ? $('page-size').dataset.px : $('page-size').title;
    }
    const margin = viewport.clientWidth < 620 ? 24 : 65;
    const scale = Math.max(.01, Math.min((viewport.clientWidth-margin)/sheet.width,
      (viewport.clientHeight-margin*.82)/sheet.height)) * zoom;
    art.style.width = sheet.width*scale+'px';
    art.style.height = sheet.height*scale+'px';
    $('fit').textContent = zoom === 1 ? t('fit') : Math.round(zoom*100)+'%';
    $('zoom-in').disabled = zoom >= 6;
    $('zoom-out').disabled = zoom <= .5;
  }
  function magnify(value) {
    const loc = art.getBoundingClientRect(), rect = viewport.getBoundingClientRect();
    const x = (rect.left + viewport.clientWidth/2-loc.left)/loc.width;
    const y = (rect.top + viewport.clientHeight/2-loc.top)/loc.height;
    zoom = Math.min(6,Math.max(.5,value));
    size();
    viewport.scrollLeft = art.clientWidth*x-viewport.clientWidth/2;
    viewport.scrollTop = art.clientHeight*y-viewport.clientHeight/2;
  }

  function preview() {
    const svg = new DOMParser().parseFromString(sheet.svg(layer),'image/svg+xml').documentElement;
    if (svg.localName !== 'svg') throw Error(t('invalid'));
    art.replaceChildren(document.importNode(svg,true));
    art.dataset.profile = layout.preset;
    art.dataset.alpha = String(layout.transparent || !!layer);
    size();
  }

  function labelEditor() {
    const edit = layout.labels[item];
    $('label-edits').hidden = !edit || !layout.annotate || layout.label_mode === 'off';
    if (!edit) return;
    $('element').value = String(item);
    const part = view.optics[item];
    const side = view.sides?.find(s => s.pl.name === part.section) || view;
    const localIndex = side.optics.findIndex(o => o.key[0] === part.key[0] && o.key[1] === part.key[1]);
    const shown = sheet?.positions.find(p => p[0] === item)?.[3];
    const currentName = shown || scope.OSOFigureLabels.captions(side, layout.label_mode)[localIndex] || part.caption;
    $('label').value = edit.name ?? currentName;
    $('label').title = part.key.join(' · ');
    $('reset-label').disabled = edit.name == null && !edit.at;
    $('align').disabled = !layout.labels.some(l => l.at);
  }

  function controls() {
    const u = layout;
    const paper = u.preset === 'paper', video = u.preset === 'video';
    $('undo').disabled = !undo.length;
    $('redo').disabled = !redo.length;
    $('preset').value = u.preset;
    $('width-row').hidden = !paper;
    $('width-mm').value = u.width_mm;
    $('stroke').value = u.stroke_percent;
    $('stroke-value').textContent = u.stroke_percent+'%';
    $('layer-row').hidden = $('export-layers').hidden = !video;
    for (const option of $('layer').options) {
      option.disabled = !!option.value && !sheet.visible.includes(option.value);
    }
    $('layer').value = layer;
    $('lock-frame').checked = !!u.frame_mm;
    $('input-mm').value = u.input_mm ?? '';
    $('input-mm').placeholder = t('fullInput');
    $('label-mode').value = u.label_mode;
    $('label-mode').disabled = !u.annotate;
    for (const k of ['mono','transparent','scale','pupils','annotate','arrows']) $(k).checked = u[k];
    $('transparent').disabled = !!layer;
    $('backdrop-row').hidden = !u.transparent && !layer;
    if (layer) $('transparent').checked = true;
    $('arrows').disabled = !sheet.channels.rays.length;
    const sizes = [...new Set([80,90,100,110,120,135,u.font_percent])].sort((a,b) => a-b);
    menu('font-percent',sizes.map(v => [v,v+'%']),u.font_percent);
    $('pupils').disabled = !sheet.channels.rays.some(r => r.pupils.length);
    menu('dpi', [[300,paper?'300 dpi':video?'1920 × 1080':'1200 px'],
      [600,paper?'600 dpi':video?'3840 × 2160':'2400 px']],u.png_dpi);
    menu('plane',cuts.map(c => [c.pl.name, c.sides ? c.pl.name.split('+').join(' + ') :
      c.pl.name+' · '+c.pl.normal+' = '+scope.OSOFigurePaths.n(c.pl.offset)+' mm']),view.pl.name);
    $('plane').disabled = cuts.length < 2;
    const basis = view.pl.basis;
    $('plane').title = basis ? ['u','v','n'].map(k => k.toUpperCase()+' = ('+
      basis[k].map(scope.OSOFigurePaths.n).join(', ')+')').join(' · ') : '';
    const list = view.wave.map(w => [w,w+' nm']);
    if (!list.length || list.length>1 || u.wavelength_nm==='all' || view.rays.some(r => r.lambda==null)) {
      list.unshift(['all', list.length ? t('all') : view.rays.length ? t('unknown') : t('sourceOnly')]);
    }
    menu('wave',list,u.wavelength_nm);
    $('wave').disabled = list.length < 2;
    const {angles,available} = sheet.channels;
    $('fields-row').hidden = !angles || available <= 3;
    const fieldOptions = [['all',t('allFields')+' · '+available],['three',t('evenly')+' · 3']];
    if (available > 5) fieldOptions.push(['five',t('evenly')+' · 5']);
    menu('fields', fieldOptions, available <= 5 && u.fields === 'five' ? 'all' : u.fields);
    const describe = o => (o.section ? o.section+' · ' : '') +
      (o.key[1] === o.caption ? o.caption : o.key[1]+' · '+o.caption);
    const options = [['',t('off')]];
    if (!view.sides) {
      if (u.pupils && scope.OSOFigurePaths.crossing(sheet.channels)) options.push(['waist',t('waist')]);
      for (const o of view.optics) {
        options.push([state.detailId(o),describe(o)]);
      }
    }
    menu('detail',options,u.detail || '');
    $('detail').disabled = !!view.sides || options.length < 2;
    $('magnify-row').hidden = !u.detail;
    menu('magnify',[2,4,8,16,32,64,128].map(z => [z,'×'+z]),u.magnification);
    menu('element',view.optics.map((o,i) => [i,describe(o)]),item);
    labelEditor();
    const px = sheet.pixels+' × '+sheet.rows+' px';
    $('page-size').title = (paper ? u.width_mm+' × '+(+sheet.height.toFixed(1))+' mm   ·   ' : '')+px;
    $('page-size').dataset.px = px;
    $('page-size').textContent = viewport.clientWidth < 395 ? px : $('page-size').title;
    $('summary').textContent = view.pl.name+'   ·   '+(view.sides ? view.sides[0].optics.length : view.optics.length)+
      ' '+t('objects')+'   ·   '+(sheet.channels.rays.length ? sheet.channels.rays.length+' '+t('groups') : t('sourceOnly'));
    $('hint').hidden = !u.annotate || !sheet.positions.length || (layer && layer!=='labels');
    $('overlap').hidden = !sheet.risk.length;
    $('overlap').textContent = t('alert');
    $('save-svg').disabled = $('save-layout').disabled = false;
    $('save-png').disabled = $('export-layers').disabled = exporting;
  }

  // Remember the cut's own edits, and what each use was last set to in this session.
  function keep(memory = uses) {
    lastPlane.set(view.pl.name,layout);
    uses = {...memory,[layout.preset]:state.usage(layout)};
  }
  // A failed load never evicts a usable figure. Histories contain only small, immutable
  // style objects, and switching back to a cut restores edits made on that cut.
  function apply(next, result, memory) {
    const target = state.choose(cuts,next.plane,locale);
    const ready = result || render.composition(target,next,locale);
    if (view !== target) { zoom = 1; item = 0; }
    view = target;
    layout = next;
    sheet = ready;
    if (next.preset !== 'video' || !sheet.visible.includes(layer)) layer = '';
    keep(memory);
    preview();
    controls();
  }
  const here = () => ({layout,uses});
  function remember(previous) {
    if (!previous || previous.layout === layout) return;
    undo.push(previous);
    if (undo.length > 60) undo.shift();
    redo = [];
    controls();
  }
  function change(patch) {
    const previous = here();
    const next = {...layout,...patch};
    if (next.detail==='waist' && (!next.pupils || patch.wavelength_nm != null)) next.detail = null;
    try { apply(next); remember(previous); }
    catch (error) { controls(); notify(error.message,true); }
  }
  function walk(from,to) {
    if (!from.length) return;
    to.push(here());
    const step = from.pop();
    apply(step.layout,null,step.uses);
  }
  function labelList(edit, initial = layout, index = item) {
    return initial.labels.map((label,i) => i===index ? {...label,...edit} : label);
  }
  function start({scene,name,theme='light',locale:language='en',save,onClose:leave,layout:file,options,refresh}) {
    onClose = leave;
    useCurrent = refresh;
    saveToHost = save;
    preferences({theme,locale:language});
    $('close-figure').hidden = !onClose;
    $('open-data').hidden = $('language').hidden = !!onClose;
    openData(scene,name,file,options);
  }
  function openData(scene,name,file,options,memory = {}) {
    const next = state.views(scene,locale);
    const start = state.setup(next,file,options,locale);
    const ready = render.composition(start.view,start.layout,locale);
    cuts = next;
    source = String(name || 'Optics').split(/[\\/]/).pop();
    $('source-name').textContent = source;
    $('source-name').title = source;
    lastPlane.clear();
    undo = [];
    redo = [];
    layer = '';
    $('controls').inert = false;
    apply(start.layout,ready,memory);
    return start.matched;
  }

  function wire(id, event, listener) { $(id).addEventListener(event,listener); }
  const select = (id, fn) => wire(id,'change',e => fn(e.target.value));
  select('preset',value => { layer = ''; change(uses[value] || state.preset(value)); });
  select('width-mm',v => change({width_mm:Number(v)}));
  select('dpi',v => change({png_dpi:Number(v)}));
  select('wave',v => change({wavelength_nm:v==='all' ? 'all' : Number(v)}));
  select('font-percent',v => change({font_percent:Number(v)}));
  select('fields',v => change({fields:v}));
  select('detail',v => change({detail:v || null}));
  select('magnify',v => change({magnification:Number(v)}));
  select('element',v => { item = Number(v); labelEditor(); });
  select('label-mode',v => change({label_mode:v}));
  select('plane',v => {
    const other = state.choose(cuts,v,locale);
    // Only what belongs to the cut comes back with it. The use and its settings stay as they are.
    const {plane,basis,offset_mm,vertical,labels,frame_mm,input_mm,detail,magnification,wavelength_nm} = lastPlane.get(v) ||
      {...state.defaults(other),magnification:layout.magnification,input_mm:layout.input_mm};
    change({plane,basis,offset_mm,vertical,labels,frame_mm,input_mm,detail,magnification,wavelength_nm});
  });
  select('layer',v => {
    if (v==='labels' && !layout.annotate && !layout.scale) notify(t('unlabelled'));
    layer = v;
    preview();
    controls();
  });
  // Seen behind a transparent preview only. Neither the layout nor an exported file has it.
  select('backdrop',v => { art.dataset.backdrop = v; });
  for (const k of ['mono','transparent','scale','pupils','annotate','arrows']) {
    wire(k,'change',e => change({[k]:e.target.checked}));
  }
  wire('lock-frame','change',e => change({frame_mm:e.target.checked ? state.frame(view,layout.input_mm) : null}));
  // A locked frame was taken for the former length.
  select('input-mm',v => change({input_mm:Number(v) > 0 ? Number(v) : null,frame_mm:null}));
  wire('stroke','input',e => {
    startWeight ||= here();
    layout = {...layout,stroke_percent:Number(e.target.value)};
    sheet = render.composition(view,layout,locale);
    preview();
    $('stroke-value').textContent = layout.stroke_percent+'%';
  });
  wire('stroke','change',() => {
    keep();
    remember(startWeight);
    startWeight = null;
  });
  wire('label','change',e => {
    const name = e.target.value.trim();
    if (!state.validLabel(name)) { notify(t('nameError'),true); labelEditor(); return; }
    change({labels:labelList({name})});
  });
  wire('label','keydown',e => {
    if (e.key === 'Enter' && !e.isComposing) e.target.blur();
  });
  wire('reset-label','click',() => change({labels:labelList({name:null,at:null})}));
  wire('align','click',() => change({labels:layout.labels.map(l => ({...l,at:null}))}));
  wire('reset','click',() => { if (layout) { zoom = 1; layer = ''; change(state.defaults(view,layout.preset)); } });
  wire('undo','click',() => walk(undo,redo));
  wire('redo','click',() => walk(redo,undo));
  wire('zoom-out','click',() => magnify(zoom/1.25));
  wire('zoom-in','click',() => magnify(zoom*1.25));
  wire('fit','click',() => magnify(1));
  wire('close-figure','click',() => onClose?.());
  wire('use-current','click',() => {
    const result = useCurrent?.();
    if (!result) { updateAvailable(false); notify(t('noUpdate')); return; }
    try {
      const matched = openData(result.scene,result.name,layout,undefined,uses);
      result.accept();
      notify(t('matched')+'  '+matched+' / '+layout.labels.length);
    } catch (e) { notify(e.message,true); }
  });
  wire('language','click',() => preferences({locale:locale==='en'?'zh-CN':'en',theme:document.documentElement.dataset.theme}));
  new ResizeObserver(size).observe(viewport);

  const point = event => {
    const b = art.getBoundingClientRect();
    return [(event.clientX-b.left)/b.width,(event.clientY-b.top)/b.height];
  };
  art.addEventListener('pointerdown',e => {
    const label = e.target.closest('[data-label]');
    if (!label || e.button || drag || !e.isPrimary) return;
    e.preventDefault();
    item = Number(label.dataset.label);
    const [,x,y] = sheet.positions.find(p => p[0]===item);
    const [u,v] = point(e);
    drag = {id:e.pointerId,start:here(),dx:x/sheet.width-u,dy:y/sheet.height-v};
    art.setPointerCapture(e.pointerId);
    art.dataset.moving = 'true';
    labelEditor();
  });
  art.addEventListener('dblclick',e => {
    if (!e.target.closest('[data-label]')) return;
    $('label').focus();
    $('label').select();
  });
  art.addEventListener('pointermove',e => {
    if (drag?.id !== e.pointerId) return;
    const [u,v] = point(e);
    const at = [u+drag.dx,v+drag.dy].map(n => +Math.min(1,Math.max(0,n)).toFixed(6));
    layout = {...drag.start.layout,labels:labelList({at},drag.start.layout)};
    sheet = render.composition(view,layout,locale);
    preview();
  });
  function finish(cancel) {
    if (!drag) return;
    const current = drag;
    drag = null;
    art.dataset.moving = 'false';
    if (art.hasPointerCapture(current.id)) art.releasePointerCapture(current.id);
    if (cancel) apply(current.start.layout);
    else {
      keep();
      remember(current.start);
    }
  }
  art.addEventListener('pointerup',() => finish(false));
  art.addEventListener('lostpointercapture',() => finish(false));
  art.addEventListener('pointercancel',() => finish(true));
  document.addEventListener('keydown',e => {
    if (e.isComposing || $('source-dialog').open) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (drag) finish(true);
      else if (zoom !== 1) magnify(1);
      else onClose?.();
      return;
    }
    if (!layout || e.target.matches('input, textarea, select') || drag) return;
    if ((e.ctrlKey || e.metaKey) && ['z','y'].includes(e.key.toLowerCase())) {
      e.preventDefault();
      if (e.shiftKey || e.key.toLowerCase()==='y') walk(redo,undo);
      else walk(undo,redo);
    }
  });

  async function load(file, isLayout) {
    if (!file) return;
    const ticket = ++inputTicket;
    try {
      if (file.size>160*1024*1024) throw Error(t('tooLarge'));
      const data = JSON.parse(await file.text());
      if (ticket!==inputTicket) return;
      if (isLayout) {
        if (!layout) throw Error(t('noData'));
        const result = state.restore(cuts,data,locale);
        const previous = here();
        apply(result.layout);
        remember(previous);
        notify(t('matched')+'  '+result.matched+' / '+layout.labels.length);
      } else {
        openData(data,file.name);
        notify(t('loaded')+'  '+file.name);
      }
    } catch (error) { notify(error instanceof SyntaxError ? t('invalid') : error.message,true); }
  }
  for (const [btn,input] of [['open-data','data-file'],['load-layout','layout-file']]) {
    wire(btn,'click',() => $(input).click());
    wire(input,'change',e => { load(e.target.files[0],input==='layout-file'); e.target.value = ''; });
  }

  function filename(part = layer) {
    const stem = source.replace(/(?:\.scene|\.project)?\.json$/i,'').replace(/[^\p{L}\p{N}._-]/gu,'_').slice(0,52) || 'Optics';
    return stem+'_'+layout.preset+'_'+view.pl.name.replace('+','-')+(part ? '_'+part : '');
  }
  // False when the app refuses the file. The app or the browser asks where to save it.
  function save(blob,name) {
    if (saveToHost) return saveToHost(name,blob)===true;
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url),30000);
    return true;
  }
  function download(blob,name) {
    if (!save(blob,name)) throw Error(t('denied'));
    notify(t(saveToHost ? 'sent' : 'saved'));
  }
  async function busy(job) {
    exporting = true;
    $('save-png').disabled = $('export-layers').disabled = true;
    notify(t('working'),false,60000);
    try { await job(); }
    catch (e) { notify(e.message,true); }
    finally {
      exporting = false;
      $('save-png').disabled = $('export-layers').disabled = false;
    }
  }
  wire('save-layout','click',() => {
    try { download(new Blob([JSON.stringify(layout,null,2)+'\n'],{type:'application/json'}),filename()+'.layout.json'); }
    catch (e) { notify(e.message,true); }
  });
  wire('save-svg','click',() => {
    try {
      const svg = sheet.svg(layer);
      if (saveToHost) {
        $('svg-code').value = svg;
        $('copy-note').textContent = t('copyHint');
        $('source-dialog').showModal();
        $('svg-code').select();
      } else download(render.svgBlob(svg),filename()+'.svg');
    } catch (e) { notify(e.message,true); }
  });
  wire('save-png','click',() => busy(async () => {
    const name = filename()+'.png';
    download(await render.png(sheet,layer),name);
  }));
  // Every plate comes from the sheet on screen at the click, whatever is edited meanwhile.
  wire('export-layers','click',() => busy(async () => {
    const shot = sheet, stem = filename('');
    const empty = render.layers.filter(k => !shot.visible.includes(k));
    const note = empty.length ? '\n'+t('skipped')+empty.map(k => t(k==='labels' ? 'notes' : k)).join(', ') : '';
    const files = [];
    for (const part of ['',...shot.visible]) {
      files.push({name:stem+'_'+(part || 'composite')+'.png',blob:await render.png(shot,part)});
    }
    let result = saveToHost ? 'sent' : 'saved';
    if (!save(await render.zip(files),stem+'_layers.zip')) {
      result = 'separate';
      for (const [i,{name,blob}] of files.entries()) {
        if (i) await new Promise(resolve => setTimeout(resolve,HOST_SAVE_MS));
        if (!save(blob,name)) throw Error(t('denied')+'  '+name);
      }
    }
    notify(t(result)+note,false,7000);
  }));
  wire('copy','click',async () => {
    $('svg-code').select();
    try {
      await navigator.clipboard.writeText($('svg-code').value);
      $('copy-note').textContent = t('copied');
    } catch (_) { $('copy-note').textContent = t('copyHint'); }
  });
  wire('dismiss','click',() => $('source-dialog').close());

  function updateAvailable(available) {
    if ($('use-current').hidden === available) $('use-current').hidden = !available;
  }
  scope.OSOFigureApp = {start,preferences,updateAvailable};
  const input = $('figure-input');
  if (input || window.parent === window) {
    try {
      if (!input) throw Error(t('noData'));
      start(JSON.parse(input.textContent));
    } catch (e) {
      $('open-data').hidden = false;
      $('controls').inert = true;
      $('save-svg').disabled = $('save-png').disabled = $('save-layout').disabled = true;
      notify(e.message,true);
    } finally { input?.remove(); }
  }
})(window);
