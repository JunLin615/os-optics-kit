/* Coordinates are physical section millimetres until mapped to paper. Keep optics, paths
 * and editable annotations separate to allow identical registration across video layers. */
(function (scope) {
  'use strict';
  function n(x) {
    if (!Number.isFinite(x)) throw Error('Invalid section coordinate');
    return String(+x.toFixed(6));
  }
  const escape = s => String(s).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff\ud800-\udfff]/gu, '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
  const xy = p => n(p[0]) + ' ' + n(p[1]);
  const attr = (k, v) => ' ' + k + '="' + escape(v) + '"';
  const opacity = f => attr('opacity', n(f));
  const group = (id, body, extra = '') => '<g id="' + id + '"' + extra + '>' + body + '</g>' + '\n';
  const rect = (x,y,w,h,fill,stroke='none',width=0,extra='') => '<rect x="' + n(x) + '" y="' + n(y) +
    '" width="' + n(w) + '" height="' + n(h) + '" fill="' + fill + '" stroke="' + stroke +
    '" stroke-width="' + n(width) + '"' + extra + '/>';
  const shape = (d,fill,c,w,extra='') => '<path d="' + d + '" fill="' + fill + '" stroke="' + c +
    '" stroke-width="' + n(w) + '"' + extra + '/>';
  const path = (points,c,w,extra='') => points.length < 2 ? '' : shape('M' + points.map(xy).join('L'), 'none', c, w, extra);
  const poly = (points,fill,c,w,extra='') => shape('M' + points.map(xy).join('L') + 'Z', fill, c, w, extra);
  const text = (x,y,content,size,c,anchor='middle',weight=400,extra='') =>
    '<text x="' + n(x) + '" y="' + n(y + size * .34) + '" fill="' + c + '" font-size="' + n(size) +
    '" text-anchor="' + anchor + '" font-weight="' + weight + '"' + extra + '>' + escape(content) + '</text>';
  const dist = (a,b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

  function style(layout) {
    const {preset, mono, width_mm} = layout;
    const video = preset === 'video', article = preset === 'article';
    const width = article ? 120 : video ? 192 : width_mm;
    const narrow = width === 90;
    const fs = layout.font_percent/100 * (video ? 3.9 : article ? 3.65 : narrow ? 2.55 : 3.08);
    const lw = layout.stroke_percent / 100 * (video ? 1.55 : article ? 1.32 : narrow ? .82 : 1);
    const colors = video
      ? ['#0d1c2b','#f1f7ff','#183e55','#22516b','#50728d','#9dc9e4','#91e0ef','#6b879c','#a9c1d3','#eef5ff']
      : ['#ffffff','#152d42','#e2eff5','#cce2ed','#accada','#274a62','#14657a','#8199ab','#6a8397','#233249'];
    if (mono) {
      const grays = video ? ['#141414','#ffffff','#292929','#444444','#808080','#dddddd','#ffffff','#777777','#cccccc','#ffffff']
        : ['#ffffff','#151515','#eeeeee','#dedede','#bfbfbf','#2a2a2a','#161616','#999999','#6c6c6c','#131313'];
      colors.splice(0, colors.length, ...grays);
    }
    const [paper,ink,glass,glass2,plate,edge,face,mirror,guide,common] = colors;
    return {width, narrow, fs, lw, article, video, mono, paper, ink, glass, glass2, plate, edge, face, mirror, guide, common};
  }

  function optics(s, a, map, prefix) {
    const {lw, ink, face, edge} = a;
    const width = lw * (s.optics.length > 9 ? .173 : .218);
    return s.optics.map((o, i) => {
      let body = '';
      if (o.type === 'thin') {
        const points = o.axis.map(map);
        body = path(points, face, .32 * lw);
        if (o.symbol?.length) {
          for (const symbol of o.symbol) body += path(symbol.map(map), face, .29 * lw);
        } else if (o.f) {
          for (const [p, q] of [points, points.slice().reverse()]) {
            const length = dist(p, q);
            if (length < 1e-6) continue;
            const scale = Math.min(1.1 * lw, length * .27) / length;
            const dx = (q[0]-p[0]) * scale, dy = (q[1]-p[1]) * scale;
            const end = [p[0]+dx,p[1]+dy];
            const [tip, base] = o.f > 0 ? [p,end] : [end,p];
            body += path([[base[0]-dy,base[1]+dx],tip,[base[0]+dy,base[1]-dx]], face, .29*lw);
          }
        }
      } else if (o.type === 'plane' && o.axis) {
        body = path(o.axis.map(map), ink, .48*lw);
      } else if (o.type === 'stop') {
        for (const line of o.lines) body += path(line.map(map), ink, .56*lw);
        if (!o.lines.length) {
          for (const tick of o.ticks || []) {
            const p = map(tick);
            const sign = tick[1] < (o.box[1]+o.box[3])/2 ? -1 : 1;
            body += path([p,[p[0],p[1]+sign*lw*1.25]], ink, .5*lw);
          }
        }
      } else {
        for (const [j, profile] of o.profiles.entries()) {
          const fill = o.type === 'mirror' ? a.mirror : o.faces ? a.plate : j%2 ? a.glass2 : a.glass;
          if (profile.length > 2) body += poly(profile.map(map), fill, edge, width);
        }
        if (!o.profiles.length) {
          for (const line of o.lines) body += path(line.map(map), edge, width);
        }
        for (const line of o.faces || []) body += path(line.map(map), o.type === 'mirror' ? ink : face, .44*lw);
      }
      return group(prefix + 'element-' + (i+1), body, attr('data-element', o.key[0]) + attr('data-member', o.key[1]));
    }).join('');
  }

  function spectral(a, wave) {
    if (a.mono || wave == null) return a.common;
    const idx = wave < 380 || wave > 750 ? 6 : wave < 475 ? 0 : wave < 505 ? 1 :
      wave < 565 ? 2 : wave < 598 ? 3 : wave < 625 ? 4 : 5;
    return (a.video ? ['#629bff','#5cd9fe','#41e49e','#ffcf60','#ffa055','#ff7365','#eb87d0'] :
      ['#2359cf','#007d9e','#00794f','#9a6700','#bd5310','#cb332a','#9c3076'])[idx];
  }

  function channels(s, layout, a) {
    let rays = s.rays.filter(r => layout.wavelength_nm === 'all' || r.lambda === layout.wavelength_nm);
    const waves = Array.from(new Set(rays.map(r => r.lambda))).sort((x,y) => x-y);
    const angles = rays.length > 1 && waves.length === 1 && !rays.some(r => r.parent) &&
      new Set(rays.map(r => r.angle?.toFixed(3))).size === rays.length && rays.every(r => Number.isFinite(r.angle));
    const available = rays.length;
    if (angles) {
      const keep = layout.fields === 'three' ? 3 : layout.fields === 'five' ? 5 : available;
      if (keep < rays.length) {
        rays.sort((x,y) => x.angle-y.angle);
        rays = Array.from({length:keep}, (_,i) => rays[Math.round(i*(available-1)/(keep-1))]);
      }
      rays.sort((l,r) => Math.abs(l.angle)-Math.abs(r.angle));
    }
    const palette = a.video
      ? ['#62cdff','#ffab58','#58ebbf','#d6a2ff','#ff7c88','#d5e85a','#879dff']
      : ['#0069ae','#cd5116','#007e66','#7e4fa3','#a6325e','#66721a','#334e91'];
    const patterns = ['', '2.2 .8', '3.5 .75 .4 .75', '1.1 .72', '.3 .65', '2.2 .55 .35 .55', '3.4 .82'];
    const styles = rays.map((r, i) => {
      const index = angles ? i : waves.indexOf(r.lambda);
      const pattern = patterns[index % patterns.length];
      return {
        color: a.mono ? a.ink : angles ? palette[i % palette.length] : spectral(a, r.lambda),
        dash: a.mono && pattern ? attr('stroke-dasharray', pattern) : '',
      };
    });
    return {rays, waves, angles, styles, available};
  }

  // Build one nonzero fill per fan so that at a fold the two legs do not cancel
  // or double the opacity. Projected pupil samples with different lengths are
  // kept as separate paths, never joined through an obstruction.
  function envelope(upper, lower) {
    const commands = [];
    for (let j = 1; j < upper.length; j++) {
      const quad = [upper[j-1],upper[j],lower[j],lower[j-1]];
      const area = quad.reduce((sum, p, i) => {
        const q = quad[(i+1)%4];
        return sum + p[0]*q[1]-p[1]*q[0];
      }, 0);
      if (area < 0) quad.reverse();
      commands.push('M'+quad.map(xy).join('L')+'Z');
    }
    return commands.join('');
  }

  // Use the recorded direction of travel. One unobstructed length per ray group
  // keeps markers away from folds and away from other markers on a common leg.
  function arrows(ch, a, map) {
    const marks = [], centers = [];
    ch.rays.forEach((ray,i) => {
      const line = ray.chief.map(map);
      const legs = line.slice(1).map((q,j) => ({p:line[j], q, length:dist(line[j],q)}));
      legs.sort((l,r) => r.length-l.length);
      for (const {p,q,length} of legs) {
        if (length < 4*a.fs) break;
        const x = (p[0]+q[0])/2, y = (p[1]+q[1])/2;
        if (centers.some(b => dist([x,y],b) < a.fs)) continue;
        centers.push([x,y]);
        const dx = (q[0]-p[0])/length, dy = (q[1]-p[1])/length;
        const at = (u,v) => [x+a.lw*(u*dx-v*dy), y+a.lw*(u*dy+v*dx)];
        marks.push(poly([at(1.1,0),at(-.95,.71),at(-.62,0),at(-.95,-.71)],ch.styles[i].color,'none',0));
        break;
      }
    });
    return marks.join('');
  }

  // Lines of different colours that lie on one another take turns along the path, so that each colour shows.
  function turns(a, colors, i) {
    const all = [...new Set(colors)];
    if (all.length < 2) return '';
    const dash = 2.4*a.lw;
    return attr('stroke-linecap','butt') + attr('stroke-dasharray', n(dash)+' '+n(dash*(all.length-1))) +
      attr('stroke-dashoffset', n(-dash*all.indexOf(colors[i])));
  }

  // One sample per wavelength is drawn over the last. Give each stretch closer than a stroke its turn; a stretch
  // where the wavelengths separate stays a solid line of its own colour.
  function samplePath(line, i, others, colors, a, width, extra) {
    const near = j => others.map((other, k) => k === i || (colors[k] !== colors[i] && j < other.length &&
      dist(other[j-1],line[j-1]) < width && dist(other[j],line[j]) < width) ? colors[k] : null).filter(Boolean);
    const runs = [];
    for (let j = 1; j < line.length; j++) {
      const shared = near(j).sort(), key = shared.join();
      if (runs.at(-1)?.key === key) runs.at(-1).points.push(line[j]);
      else runs.push({key, shared, points:[line[j-1],line[j]]});
    }
    return runs.map(r => path(r.points, colors[i], width, extra + turns(a, r.shared, r.shared.indexOf(colors[i])))).join('');
  }

  function light(ch, a, layout, map, prefix) {
    const {rays,styles} = ch;
    const dense = rays.length > 4;
    const crowded = rays.length >= 8 || (a.mono && dense) || (a.narrow && dense);
    const edges = [], centers = [], segments = new Map();
    const fans = rays.map(r => layout.pupils ? r.pupils.map(line => line.map(map)) : []);
    const colors = styles.map(s => s.color);
    const mixed = !a.mono && ch.waves.length > 1;
    for (const [i, r] of rays.entries()) {
      const {color, dash} = styles[i];
      if (layout.pupils && r.pupils.length) {
        const samples = fans[i];
        const first = samples[0], last = samples.at(-1);
        let fan = '';
        if (first !== last && first.length === last.length && first.length === r.chief.length) {
          fan += shape(envelope(first, last), color, 'none', 0, opacity(crowded ? .012 : dense ? .038 : a.video ? .18 : .107));
        }
        for (const [k, line] of samples.entries()) {
          const boundary = line === first || line === last;
          const value = crowded ? (boundary ? .35 : .14) : (boundary ? (dense ? .54 : .84) : .32);
          const width = a.lw*(boundary ? .143 : .106), extra = opacity(value) + (dense ? '' : dash);
          fan += mixed ? samplePath(line, i, fans.map(f => f[k] || []), colors, a, width, extra) :
            path(line, color, width, extra);
        }
        edges.push(group(prefix+'fan-'+(i+1), fan));
      }
      // A coincident projected line can have distinct sources. Only group
      // exact, directed, shared 3-D segments; never merge nearby or crossing rays.
      const world = r.main?.points;
      if (world && world.length === r.chief.length && ch.waves.length > 1 && !r.sampled) {
        for (let j = 1; j < r.chief.length; j++) {
          const k = JSON.stringify([world[j-1], world[j]]);
          if (!segments.has(k)) segments.set(k, {p:r.chief[j-1], q:r.chief[j], owners:[]});
          segments.get(k).owners.push(i);
        }
      } else {
        centers.push(group(prefix+'path-'+(i+1),
          path(r.chief.map(map), color, a.lw*(crowded ? .154 : dense ? .20 : layout.pupils ? .249 : .32), (crowded ? opacity(.74) : '') + dash)));
      }
    }
    // A lens parts the chief rays of an oblique field by less than a stroke. They take turns like the ones on one path.
    const legs = [...segments.values()].map(leg => ({owners:leg.owners, line:[map(leg.p),map(leg.q)],
      colors:[...new Set(leg.owners.map(i => colors[i]))]}));
    for (const leg of legs) {
      const waves = new Set(leg.owners.map(i => rays[i].lambda));
      const pen = styles[leg.owners[0]];
      const shared = [...new Set(legs.filter(o => o.line.every((p, i) => dist(p,leg.line[i]) < .36*a.lw)).flatMap(o => o.colors))].sort();
      if (shared.length > 1) {
        for (const color of leg.colors) centers.push(path(leg.line, color, .36*a.lw, turns(a, shared, shared.indexOf(color))));
        continue;
      }
      centers.push(path(leg.line, waves.size > 1 ? a.common : pen.color,
        a.lw*(waves.size > 1 ? .36 : .25), waves.size > 1 ? '' : pen.dash));
    }
    const markers = layout.arrows && !prefix.endsWith('detail-') ? group(prefix+'direction',arrows(ch,a,map)) : '';
    return group(prefix+'samples',edges.join('')) + group(prefix+'paths',centers.join('')) + markers;
  }

  // A visual detail may follow the last actual intersection of opposing
  // pupil samples. This is a crop centre, not an estimate of a focal length.
  function crossing(ch) {
    for (const ray of ch.rays) {
      if (ray.pupils.length < 2) continue;
      const top = ray.pupils[0], bottom = ray.pupils.at(-1);
      if (top.length !== bottom.length) continue;
      for (let i = top.length-1; i > 0; i--) {
        const p = top[i-1], q = bottom[i-1];
        const u = [top[i][0]-p[0], top[i][1]-p[1]], v = [bottom[i][0]-q[0], bottom[i][1]-q[1]];
        const det = u[0]*v[1]-u[1]*v[0];
        if (Math.abs(det) < 1e-12) continue;
        const t = ((q[0]-p[0])*v[1]-(q[1]-p[1])*v[0])/det;
        const h = ((q[0]-p[0])*u[1]-(q[1]-p[1])*u[0])/det;
        if (t > 1e-7 && t <= 1+1e-8 && h > 1e-7 && h <= 1+1e-8) return [p[0]+t*u[0], p[1]+t*u[1]];
      }
    }
    return null;
  }

  scope.OSOFigurePaths = {n, escape, attr, group, rect, path, text, dist, style, optics, channels, light, crossing};
})(window);
