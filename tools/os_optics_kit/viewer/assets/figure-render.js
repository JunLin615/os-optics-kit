/* One composition for the live artboard, the editable SVG, the DPI-tagged PNG and
 * individually addressable transparent plates. Units in the SVG viewBox are mm. */
(function (scope) {
  'use strict';
  const P = scope.OSOFigurePaths, L = scope.OSOFigureLabels;
  const {n, escape, group, rect, path, text} = P;
  const layers = ['optics','rays','labels'];

  function nearest(center, lines) {
    let point = null, best = Infinity;
    for (const line of lines) {
      for (let i=1; i<line.length; i++) {
        const p = line[i-1], q = line[i], dx = q[0]-p[0], dy = q[1]-p[1];
        const t = Math.max(0,Math.min(1,((center[0]-p[0])*dx+(center[1]-p[1])*dy)/(dx*dx+dy*dy || 1)));
        const v = [p[0]+t*dx,p[1]+t*dy];
        const distance = P.dist(v,center);
        if (distance < best) { best = distance; point = v; }
      }
    }
    return point;
  }

  function detailPoint(view, ch, layout, half) {
    if (layout.detail === 'waist') return P.crossing(ch);
    const optic = view.optics.find(o => scope.OSOFigureState.detailId(o) === layout.detail);
    if (!optic) return null;
    const b = optic.box;
    const center = [(b[0]+b[2])/2, (b[1]+b[3])/2];
    // The middle of a stop is air. Anchor the detail on a measured inner rim.
    // For a prism or mirror use the actual hit on its working face when present.
    if (optic.type === 'stop') {
      const edge = optic.lines.flat().concat(optic.ticks || []);
      const score = p => P.dist(center,p);
      edge.sort((x,y) => score(x)-score(y) || x[1]-y[1]);
      return edge[0] || center;
    }
    if (optic.type === 'prism' || optic.faces) {
      for (const r of ch.rays) {
        const hits = r.stations?.map((s,i) => s.hits.includes(optic.key) ? r.chief[i] : null).filter(Boolean) || [];
        if (hits.length) return hits.sort((x,y) => P.dist(x,center)-P.dist(y,center))[0];
      }
      if (optic.faces) {
        // Native sections lack the station index. Use a recorded vertex when
        // it actually touches the face, otherwise the closest point on that face.
        for (const ray of ch.rays) {
          for (const p of ray.chief) {
            const projection = nearest(p,optic.faces);
            if (projection && P.dist(projection,p) < 1e-5) return projection;
          }
        }
        return nearest(center,optic.faces) || center;
      }
    }
    const boundaries = optic.profiles.map(ring => ring.concat([ring[0]]));
    const edge = nearest(center,boundaries.length ? boundaries : optic.lines);
    return edge && P.dist(center,edge) > half*.72 ? edge : center;
  }

  // More than eight elements often leave no room for their names. Use the names when every one of them finds a free
  // place next to its element, in both sections of a pair. A label moved or renamed by hand does not change the others.
  function placeLabels(notes, sides, layout) {
    if (layout.label_mode === 'auto' && sides.some(s => s.optics.length > 8)) {
      const free = {...layout, label_mode:'names', labels:layout.labels.map(() => ({at:null,name:null}))};
      if (notes.map(note => note.place(free)).every(p => !p.risk.length && !p.distant)) {
        return notes.map(note => note.place({...layout, label_mode:'names'}));
      }
    }
    return notes.map(note => note.place(layout));
  }

  function composition(view, layout, locale = 'en') {
    const a = P.style(layout);
    const {width, fs, lw, ink, guide, narrow, video, article} = a;
    const edge = narrow ? 4.5 : article ? 6 : 8;
    const sides = scope.OSOFigureState.shorten(view,layout.input_mm);
    const count = sides.length;
    const panels = sides.map((s,i) => {
      const ch = P.channels(s, layout, a);
      const legend = L.legend(ch,a,s,layout,count===2 ? (i===0 ? '(a)' : '(b)') : '',edge);
      return {s, ch, legend, b:layout.frame_mm?.[i] || s.box};
    });
    const header = Math.max(...panels.map(p => p.legend.height));
    const padTop = header + (layout.annotate ? fs*(video ? 2 : 3.1) : edge);
    const padBottom = (layout.scale ? 2.3*fs : 0) + (layout.annotate ? fs*(video ? 1.95 : 2.68) : edge);
    const {b} = panels[0];
    const dx = b[2]-b[0], dy = b[3]-b[1];
    const inset = !!layout.detail;
    const insetWidth = inset ? width*(narrow ? .268 : .241) : 0;
    const margin = Math.max(edge, insetWidth/(2*layout.magnification)+.58);
    const column = inset ? width-insetWidth-edge*1.47 : width;
    const maxHeight = video ? width*9/16 : width*(article ? 1.17 : count === 2 ? 1.5 : 1.18);
    const minHeight = video ? maxHeight :
      Math.min(maxHeight, Math.max(width*(article ? .635 : .31), padTop+padBottom+(inset ? insetWidth : fs*4.6))*count);
    const scale = Math.min((column-2*margin)/dx, (maxHeight/count-padTop-padBottom)/dy);
    if (!(Number.isFinite(scale) && scale>0 && dx>0 && dy>0)) {
      throw Error(locale.startsWith('zh') ? '当前画幅放不下图例，请减少标注或拆开截面。' :
        'Not enough space for this legend. Use fewer labels or a single section.');
    }
    const height = Math.max(minHeight, (padTop+padBottom+dy*scale)*count);
    const rowHeight = height/count;
    const positions = [], risk = [], notes = [], parts = {optics:'', rays:'', labels:''};
    let defs = '', first = 0;

    for (const [row, panel] of panels.entries()) {
      const {s, ch, legend, b} = panel;
      const prefix = 'fig-'+(row+1)+'-';
      const top = row*rowHeight, lower = top+rowHeight;
      const map = p => [
        column/2 + (p[0]-(b[0]+b[2])/2)*scale,
        top+(rowHeight+padTop-padBottom)/2 + (p[1]-(b[1]+b[3])/2)*scale,
      ];
      const reserved = [];
      parts.optics += group(prefix+'section',P.optics(s,a,map,prefix));
      parts.rays += group(prefix+'trace',P.light(ch,a,layout,map,prefix));
      let marks = group(prefix+'key',legend.body,' transform="translate(0 '+n(top)+')"');
      if (row) marks += path([[edge,top],[width-edge,top]],guide,.13*lw,' opacity=".55"');
      if (layout.scale) {
        const bar = L.scaleBar(a,column-edge,lower-.72*fs,scale,(column-2*edge)*.21);
        reserved.push(bar.bounds);
        marks += bar.body;
      }
      if (inset) {
        const center = detailPoint(s,ch,layout,insetWidth/(2*layout.magnification*scale));
        if (!center) throw Error(locale.startsWith('zh') ? '所选采样中没有可放大的交点，请改选元件。' :
          'No intersection in these samples. Choose an element to enlarge.');
        const zoom = layout.magnification;
        const size = insetWidth;
        const x = width-edge-size, y = top+(rowHeight+header-size)/2;
        const point = map(center);
        const local = p => [x+size/2+(p[0]-center[0])*scale*zoom, y+size/2+(p[1]-center[1])*scale*zoom];
        const area = [point[0]-size/(2*zoom),point[1]-size/(2*zoom),size/zoom,size/zoom];
        const clipId = prefix+'crop', clip = ' clip-path="url(#'+clipId+')"';
        defs += '<clipPath id="'+clipId+'">'+rect(x,y,size,size,'#fff')+'</clipPath>';
        parts.optics += group(prefix+'detail', P.optics(s,a,local,prefix+'detail-'),clip);
        parts.rays += group(prefix+'detail-trace', P.light(ch,a,layout,local,prefix+'detail-'),clip);
        const border = .18*lw;
        marks += rect(...area,'none',guide,border,' stroke-dasharray="1 .65"');
        reserved.push([area[0],area[1],area[0]+area[2],area[1]+area[3]]);
        marks += rect(x,y,size,size,'none',guide,border);
        marks += text(x,y-fs*1.06,'×'+zoom,fs*.93,ink,'start',600);
        if (layout.scale) marks += L.scaleBar(a,x+size,y+size+2.35*fs,scale*zoom,size*.56).body;
      }
      const start = first;
      notes.push({prefix, marks, place: file => L.place(s,a,ch,map,file,
        [0,top+header,column,lower,height],start,reserved,prefix)});
      first += s.optics.length;
    }
    const placed = layout.annotate && layout.label_mode !== 'off' ? placeLabels(notes,sides,layout) : [];
    for (const [i, {prefix, marks}] of notes.entries()) {
      parts.labels += group(prefix+'annotations',marks+(placed[i]?.body || ''));
      positions.push(...placed[i]?.positions || []);
      risk.push(...placed[i]?.risk || []);
    }

    const pixels = video ? (layout.png_dpi === 600 ? 3840 : 1920) :
      article ? (layout.png_dpi === 600 ? 2400 : 1200) : Math.round(width/25.4*layout.png_dpi);
    const rows = Math.round(height/width*pixels);
    const dpi = video || article ? pixels*25.4/width : layout.png_dpi;
    const desc = panels.map(({s}) => s.pl.name + ' · ' + s.pl.horizontal + ' horizontal, ' +
      s.pl.vertical + ' vertical' + (Number.isFinite(s.pl.offset) ? ', ' + s.pl.normal + ' = ' + n(s.pl.offset) + ' mm' : '')).join('. ') +
      (layout.input_mm == null ? '' : ' · incoming light drawn over its last ' + n(layout.input_mm) + ' mm');
    const basis = view.pl.basis;
    const orientation = basis ? ' · ' + ['u','v','n'].map(k => k.toUpperCase()+' = ('+
      basis[k].map(n).join(', ')+')').join(', ') : '';
    function svg(layer = '') {
      if (layer && !layers.includes(layer)) throw Error('Unknown figure layer');
      const paper = layer || layout.transparent ? '' : group('fig-paper',rect(0,0,width,height,a.paper));
      const content = layers.filter(k => !layer || k === layer).map(k => group('fig-'+k,parts[k])).join('');
      return '<svg xmlns="http://www.w3.org/2000/svg" width="'+n(width)+'mm" height="'+n(height)+
        'mm" viewBox="0 0 '+n(width)+' '+n(height)+'" font-family="'+escape(L.font)+'" stroke-linecap="round"'+
        ' stroke-linejoin="round" shape-rendering="geometricPrecision" role="img" aria-labelledby="fig-title fig-desc">\n'+
        '<title id="fig-title">'+escape(view.pl.name)+' · '+(locale.startsWith('zh') ? '光路截面' : 'Optical section')+'</title>'+
        '<desc id="fig-desc">'+escape(desc+orientation)+'</desc>\n'+(defs ? '<defs>'+defs+'</defs>\n' : '')+paper+content+'</svg>';
    }
    const visible = [];
    if (view.optics.length) visible.push('optics');
    if (panels.some(p => p.ch.rays.length)) visible.push('rays');
    if (/<(text|path|rect) /.test(parts.labels)) visible.push('labels');
    return {width,height,pixels,rows,dpi,scale,positions,risk,svg,visible,channels:panels[0].ch,
      background: layout.transparent ? null : a.paper};
  }

  function crc32(bytes) {
    let crc = -1;
    for (const byte of bytes) {
      crc ^= byte;
      for (let i=0; i<8; i++) crc = (crc>>>1)^((crc&1) ? 0xedb88320 : 0);
    }
    return (crc^-1)>>>0;
  }

  // Canvas uses its own density tag. Replace it with one pHYs after IHDR,
  // keeping the original pixel stream (including alpha) intact.
  function density(buffer, dpi) {
    const input = new Uint8Array(buffer), view = new DataView(buffer), out = [input.slice(0,8)];
    const data = new Uint8Array(21), v = new DataView(data.buffer), ppm = Math.round(dpi/.0254);
    v.setUint32(0,9);
    data.set([112,72,89,115],4);
    v.setUint32(8,ppm);
    v.setUint32(12,ppm);
    data[16] = 1;
    v.setUint32(17,crc32(data.subarray(4,17)));
    for (let i=8; i+12<=input.length;) {
      const len = view.getUint32(i), type = String.fromCharCode(...input.subarray(i+4,i+8));
      if (type!=='pHYs') out.push(input.slice(i,i+len+12));
      if (type==='IHDR') out.push(data);
      i += 12+len;
    }
    return new Blob(out,{type:'image/png'});
  }

  function svgBlob(svg) {
    return new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n',svg],{type:'image/svg+xml;charset=utf-8'});
  }

  async function png(sheet, layer='') {
    const {pixels, rows, dpi} = sheet;
    if (pixels*rows>36000000 || pixels<1 || rows<1) throw Error('Invalid bitmap dimensions.');
    const source = sheet.svg(layer).replace(/width="[\d.]+mm" height="[\d.]+mm"/,
      'width="'+pixels+'" height="'+rows+'"');
    const url = URL.createObjectURL(svgBlob(source));
    const image = new Image(), canvas = document.createElement('canvas');
    try {
      image.src = url;
      await image.decode();
      canvas.width = pixels;
      canvas.height = rows;
      const ctx = canvas.getContext('2d');
      if (!layer && sheet.background) {
        ctx.fillStyle = sheet.background;
        ctx.fillRect(0,0,pixels,rows);
      }
      ctx.drawImage(image,0,0,pixels,rows);
      const blob = await new Promise(resolve => canvas.toBlob(resolve,'image/png'));
      if (!blob) throw Error('Could not encode PNG.');
      return density(await blob.arrayBuffer(),dpi);
    } finally {
      canvas.width = canvas.height = 1;
      URL.revokeObjectURL(url);
    }
  }

  // Little-endian [value, bytes] fields of a ZIP record.
  function record(...fields) {
    const v = new DataView(new ArrayBuffer(fields.reduce((n,f) => n+f[1],0)));
    let at = 0;
    for (const [value,size] of fields) {
      if (size === 4) v.setUint32(at,value,true);
      else v.setUint16(at,value,true);
      at += size;
    }
    return v.buffer;
  }

  // PNG data is already compressed, so the archive stores each file as it is.
  async function zip(files) {
    const now = new Date(), encoder = new TextEncoder();
    const time = now.getHours()<<11 | now.getMinutes()<<5 | now.getSeconds()>>1;
    const date = now.getFullYear()-1980<<9 | now.getMonth()+1<<5 | now.getDate();
    const out = [], directory = [];
    let offset = 0;
    for (const file of files) {
      const name = encoder.encode(file.name), data = new Uint8Array(await file.blob.arrayBuffer());
      // Version 2.0, UTF-8 name, stored.
      const entry = [[20,2],[0x800,2],[0,2],[time,2],[date,2],[crc32(data),4],[data.length,4],[data.length,4],
        [name.length,2],[0,2]];
      out.push(record([0x04034b50,4],...entry),name,data);
      directory.push(record([0x02014b50,4],[20,2],...entry,[0,2],[0,2],[0,2],[0,4],[offset,4]),name);
      offset += 30+name.length+data.length;
    }
    const index = new Blob(directory);
    return new Blob([...out,index,record([0x06054b50,4],[0,2],[0,2],[files.length,2],[files.length,2],
      [index.size,4],[offset,4],[0,2])],{type:'application/zip'});
  }

  // Batch uses the identical compositor, page fonts and PNG encoder as the editor.
  function prepare({scene, layout, options, locale='en'}) {
    const state = scope.OSOFigureState;
    const resolved = state.setup(state.views(scene,locale),layout,options,locale);
    const sheet = composition(resolved.view,resolved.layout,locale);
    return {sheet, layout:resolved.layout};
  }
  scope.OSOFigureRender = {composition, prepare, layers, png, svgBlob, zip};
})(window);
