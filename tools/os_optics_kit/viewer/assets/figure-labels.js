/* Paper-space labels. Manual positions win; the remaining labels avoid them, the
 * real glass and ray traces, the legend, the scale and the enlargement window. */
(function (scope) {
  'use strict';
  const {n, path, text, group} = scope.OSOFigurePaths;
  const font = 'Arial, Helvetica, "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  const clamp = (x, lo, hi) => Math.max(lo, Math.min(x, hi));
  let context;
  function measure(value, size) {
    context ||= document.createElement('canvas').getContext('2d');
    context.font = '100px ' + font;
    return context.measureText(value).width * size / 100;
  }

  // In auto mode a short name is shown as it is and a longer one as a number. 'names' also shows the longer names.
  function captions(s, mode) {
    const prefix = {thin:'L', glass:'L', prism:'P', stop:'S', mirror:'M', plane:'D',
      filter:'F', grating:'G', rotator:'FR', splitter:'BS', waveplate:'WP', polarizer:'POL', emitter:'E'};
    const counts = new Map();
    return s.optics.map(o => {
      const name = o.caption.trim();
      const p = prefix[o.type] || 'E';
      counts.set(p, (counts.get(p) || 0) + 1);
      if (mode === 'ids' || (mode !== 'numbers' && name && name.length <= (mode !== 'names' && s.optics.length > 8 ? 4 : 10))) return name;
      return p + counts.get(p);
    });
  }

  function legend(ch, a, s, layout, panel, edge) {
    const {fs, lw, ink, width} = a;
    if (!layout.annotate) return {body:'', height:0};
    const marks = [];
    let x = edge, y = fs * 1.45;
    const size = fs * .91;
    function item(value, pen, strong) {
      const line = pen ? fs * (a.mono ? 1.78 : 1.21) : 0;
      const w = measure(value, size) * (strong ? 1.08 : 1) + (pen ? line + .38*fs : 0);
      if (x > edge && x+w > width-edge) { x = edge; y += 1.55*fs; }
      if (pen) {
        marks.push(path([[x,y],[x+line,y]],pen.color,.34*lw,pen.dash));
        x += line + .38*fs;
      }
      marks.push(text(x,y,value,size,pen ? pen.color : ink,'start',strong ? 600 : 400));
      x += measure(value,size) + fs*(strong ? 1.43 : .98);
    }
    if (panel) item(panel+'  '+s.pl.name, null, true);
    // An air line stated in vacuum has many digits. Two decimals name it, unless two lines would then read the same.
    const short = ch.waves.map(w => w == null ? null : +w.toFixed(2));
    const nm = w => n(new Set(short).size === short.length ? short[ch.waves.indexOf(w)] : w) + ' nm';
    if (ch.waves.length === 1 && ch.waves[0] != null) {
      item('λ = ' + nm(ch.waves[0]), null, false);
    }
    if (ch.angles && ch.rays.length <= 7) {
      ch.rays.forEach((r,i) => item(String(+r.angle.toFixed(2))+'°',ch.styles[i]));
    } else if (ch.angles) {
      const angles = ch.rays.map(r => +r.angle.toFixed(2));
      item(Math.min(...angles)+'° – '+Math.max(...angles)+'°   (N = '+angles.length+')',null);
    } else if (ch.waves.length > 1 && ch.waves.length <= 10) {
      for (const wave of ch.waves) {
        if (wave != null) item(nm(wave),ch.styles[ch.rays.findIndex(r => r.lambda === wave)]);
      }
    }
    return {body:marks.join(''), height:marks.length ? y+fs*.73 : 0};
  }

  function scaleBar(a, right, bottom, scale, maxWidth) {
    const {lw, fs, ink} = a;
    const target = maxWidth / scale;
    const order = Math.pow(10, Math.floor(Math.log10(target)));
    const mm = +(([10,5,2,1].find(v => v*order <= target) || 1) * order).toPrecision(6);
    const value = mm >= 1 ? mm+' mm' : mm >= .001 ? +(mm*1000).toPrecision(6)+' µm' : +(mm*1e6).toPrecision(6)+' nm';
    const length = mm*scale, size = fs*.86, w = Math.max(measure(value,size),length);
    const cap = .35*fs, x = right-w/2, left = x-length/2, end = x+length/2, y = bottom-cap;
    const line = path([[left,y],[end,y]],ink,.37*lw) +
      path([[left,y-cap],[left,y+cap]],ink,.29*lw) + path([[end,y-cap],[end,y+cap]],ink,.29*lw);
    return {body:line+text(x,y-1.11*fs,value,size,ink), bounds:[right-w-.64*fs,y-1.96*fs,right+fs,bottom+fs]};
  }

  function intersects([p,q], rect) {
    let lo = 0, hi = 1;
    for (let i=0; i<2; i++) {
      const d = q[i]-p[i];
      if (Math.abs(d)<1e-9) {
        if (p[i]<rect[i] || p[i]>rect[i+2]) return false;
        continue;
      }
      const u = (rect[i]-p[i])/d, v = (rect[i+2]-p[i])/d;
      lo = Math.max(lo, Math.min(u,v));
      hi = Math.min(hi, Math.max(u,v));
    }
    return hi >= lo;
  }

  // More than eight elements often leave no room for their names. Use the names when
  // every one of them finds a free place next to its element.
  function place(s, a, ch, map, layout, region, first, reserved, prefix) {
    const put = mode => arrange(s, a, ch, map, {...layout, label_mode: mode}, region, first, reserved, prefix);
    if (layout.label_mode === 'auto' && s.optics.length > 8) {
      const named = put('names');
      if (!named.risk.length && !named.distant) return named;
    }
    return put(layout.label_mode);
  }

  function arrange(s, a, ch, map, layout, region, first, reserved, prefix) {
    const {lw, fs, guide, ink} = a;
    const boxes = s.optics.map(o => [...map(o.box.slice(0,2)),...map(o.box.slice(2))]);
    const rays = [];
    for (const r of ch.rays) {
      const outer = layout.pupils && r.pupils.length ? [r.pupils[0], r.pupils.at(-1)] : [];
      for (const line of [r.chief, ...outer]) {
        for (let i=1; i<line.length; i++) rays.push([map(line[i-1]),map(line[i])]);
      }
    }
    const [left,top,right,bottom,pageHeight] = region;
    const width = a.width;
    const overlaps = (r,b,gap) => !(r[2]+gap<b[0] || r[0]>b[2]+gap || r[1]>b[3]+gap || r[3]+gap<b[1]);
    const used = reserved.slice(), leaders = [], labels = [], positions = [], risk = [];
    let distant = false;
    const names = captions(s, layout.label_mode);
    const order = boxes.map((box, i) => ({box, i:first+i, edit:layout.labels[first+i], name:names[i]}));
    order.sort((a,b) => Number(!!b.edit.at)-Number(!!a.edit.at) || a.box[0]-b.box[0]);
    for (const {i, edit, box, name} of order) {
      const value = (edit.name ?? name).trim();
      if (!value) continue;
      const nominal = fs*(s.optics.length>9 ? .86 : .945);
      const fontSize = Math.min(nominal, (right-left-4)/Math.max(.01, measure(value,1)));
      const hw = measure(value,fontSize)*.51+.42, hh = fontSize*.68;
      const cx = (box[0]+box[2])/2, cy = (box[1]+box[3])/2;
      let best;
      function consider(x,y,cost) {
        x = clamp(x,left+hw+.65,right-hw-.65);
        y = clamp(y,top+hh+.65,bottom-hh-.65);
        const r = [x-hw,y-hh,x+hw,y+hh];
        let score = cost + Math.abs(x-cx)*.41;
        if (used.some(u=>overlaps(r,u,.65))) score += 1e6;
        if (boxes.some(b=>overlaps(r,b,.52))) score += 1e5;
        if ((!best || best.score > score) && rays.some(s=>intersects(s,r))) score += 1e4;
        if (!best || score < best.score) best = {x,y,r,score};
      }
      if (edit.at) consider(edit.at[0]*width, edit.at[1]*pageHeight, 0);
      else for (let layer=0; layer<4; layer++) {
        const dy = (1.4+layer*1.68)*fontSize;
        for (const dx of [0,-hw*.79,hw*.79,-hw*1.65,hw*1.65]) {
          consider(cx+dx, box[1]-dy, layer*1.5 + Math.abs(dx)*.75);
          consider(cx+dx, box[3]+dy, layer*1.5 + Math.abs(dx)*.75 + 1.2);
        }
        if (best.score < 5) break;
      }
      const {x,y,r,score} = best;
      positions.push([i,x,y,value]);
      used.push(r);
      if (score>=1e4 || fontSize < .8*nominal) risk.push(i);
      const u = clamp(x,box[0],box[2]), v = clamp(y,box[1],box[3]);
      const mag = Math.hypot(x-u,y-v);
      distant ||= mag > fontSize*2.4;
      if (mag>fontSize*1.9 || Math.abs(x-cx)>Math.max((box[2]-box[0])/2,fontSize)) {
        const dx = (x-u)/mag, dy = (y-v)/mag;
        const trim = Math.min(hh/Math.max(Math.abs(dy),1e-8),hw/Math.max(Math.abs(dx),1e-8))+.28;
        if (mag>trim+.72) leaders.push(path([[u+dx*.38,v+dy*.38],[x-dx*trim,y-dy*trim]],guide,.155*lw));
      }
      labels.push(text(x,y,value,fontSize,ink,'middle',a.article || a.video ? 500 : 400,
        ' data-label="'+i+'"'));
    }
    return {body:group(prefix+'leaders',leaders.join('')) + group(prefix+'labels',labels.join('')), positions, risk, distant};
  }

  scope.OSOFigureLabels = {font, captions, legend, scaleBar, place};
})(window);
