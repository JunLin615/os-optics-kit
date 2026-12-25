/* Shared by the in-product editor, the portable page and the batch exporter.
 * A layout contains style and durable element IDs. It never supplies optical data or URLs. */
(function (scope) {
  'use strict';

  const schema = 'os-optics.figure.layout';
  const toggles = ['annotate', 'scale', 'mono', 'transparent', 'pupils'];
  const tr = (locale, en, zh) => locale.startsWith('zh') ? zh : en;
  const key = label => JSON.stringify([label.element, label.member, label.section]);
  const record = value => value && typeof value === 'object' && !Array.isArray(value);
  const validLabel = name => typeof name === 'string' && name.length <= 64 &&
    !/[\u0000-\u001f\u007f\ufffe\uffff]/u.test(name) && !/[\ud800-\udfff]/u.test(name);
  const labels = view => view.optics.map(o => ({
    element: o.key[0], member: o.key[1], ...(o.section ? {section: o.section} : {}), name: null, at: null
  }));

  function views(doc, locale = 'en') {
    if (doc?.schema === 'opensci.optical_section' || Array.isArray(doc?.sections)) {
      return [scope.OSOFigureSection.prepare(doc, locale)];
    }
    const geometry = scope.OSOFigureGeometry;
    const planes = geometry.inspect(doc, locale);
    const cuts = [];
    let error;
    for (const pl of planes) {
      try { cuts.push(geometry.prepare(doc, pl, locale)); }
      catch (e) { error ||= e; } // A second cut may miss a surface. Keep the available one.
    }
    if (!cuts.length) throw error || Error(tr(locale, 'No planar cross-section.', '当前光路没有可用的共面截面。'));
    if (cuts.length === 2) {
      const pair = geometry.paired(cuts[0], cuts[1], locale);
      if (pair) cuts.push(pair);
    }
    return cuts;
  }

  function choose(cuts, plane, locale = 'en') {
    if (!plane || plane === 'auto') return cuts[0];
    const view = cuts.find(v => plane === 'paired' ? !!v.sides : v.pl.name === plane.toUpperCase());
    if (!view) throw Error(tr(locale, 'Available sections: ', '可用截面为 ') + cuts.map(v => v.pl.name).join(', '));
    return view;
  }

  function defaultWave(view) {
    if (!view.wave.length) return 'all';
    if (view.wave.length === 1) return view.wave[0];
    // Show a real multi-source combiner as a whole. For polychromatic imaging at several
    // fields, open on the available wavelength closest to the d line to keep the fan legible.
    if (view.rays.length <= view.wave.length * 2 || view.rays.some(r => r.parent)) return 'all';
    return view.wave.reduce((a, b) => Math.abs(a - 587.56) < Math.abs(b - 587.56) ? a : b);
  }

  function preset(name) {
    return {
      preset: name, width_mm: 180, stroke_percent: 100, png_dpi: 600, mono: false,
      transparent: name === 'video', scale: name === 'paper', annotate: true, pupils: true,
    };
  }

  // The settings a use owns in a layout. The rest of the layout carries over to another use.
  function usage(layout) {
    return Object.fromEntries(Object.keys(preset(layout.preset)).map(k => [k, layout[k]]));
  }

  // The page-up axis of each cut whose layout differs from versions that drew XY from below.
  function turned(view) {
    const sides = view.sides || [view];
    return sides.some(s => s.pl.up < 0) ? {vertical: sides.map(s => s.pl.vertical)} : {};
  }

  function defaults(view, name = 'paper') {
    return {
      schema, version: 2, plane: view.pl.name, wavelength_nm: defaultWave(view), ...preset(name),
      ...(view.pl.basis ? {basis: view.pl.basis, offset_mm: view.pl.offset} : {}), ...turned(view),
      labels: labels(view), label_mode: 'auto', fields: 'all', arrows: false, input_mm: null, font_percent: 100, detail: null, magnification: 4, frame_mm: null,
    };
  }

  // The part of a line from ``mm`` before the point ``to`` on, measured along the unit vector ``d``.
  function trimmed(line, to, d, mm) {
    const along = p => (p[0] - to[0]) * d[0] + (p[1] - to[1]) * d[1] + mm;
    const [a, b] = line, before = along(a), after = along(b);
    if (before >= 0 || after <= 0) return line;
    const t = before / (before - after);
    return [[a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])], ...line.slice(1)];
  }

  // The sides of a view with the light that arrives from its start drawn only over the last ``mm`` before the first
  // part it meets, and the frame that then holds everything. Light from a drawn emitter keeps its length.
  function shorten(view, mm) {
    const sides = view.sides || [view];
    if (mm == null) return sides;
    const cut = sides.map(s => {
      const fixed = s.optics.some(o => o.type === 'emitter');
      const rays = s.rays.map(r => {
        const [a, b] = r.chief, length = Math.hypot(b[0] - a[0], b[1] - a[1]);
        if (fixed || r.parent || !(length > mm)) return r;
        const d = [(b[0] - a[0]) / length, (b[1] - a[1]) / length];
        return {...r, chief: trimmed(r.chief, b, d, mm), pupils: r.pupils.map(line => trimmed(line, b, d, mm))};
      });
      const points = rays.flatMap(r => [r.chief, ...r.pupils]).flat()
        .concat(s.optics.flatMap(o => [o.box.slice(0, 2), o.box.slice(2)]));
      const box = [0, 1].map(i => points.reduce((v, p) => Math.min(v, p[i]), Infinity))
        .concat([0, 1].map(i => points.reduce((v, p) => Math.max(v, p[i]), -Infinity)))
        .map((v, i) => i < 2 ? Math.max(v, s.box[i]) : Math.min(v, s.box[i]));
      return {...s, rays, box};
    });
    if (cut.length === 1) return cut;
    const left = Math.min(...cut.map(s => s.box[0])), right = Math.max(...cut.map(s => s.box[2]));
    return cut.map((s, i) => ({...s, box: [left, sides[i].box[1], right, sides[i].box[3]]}));
  }

  function frame(view, mm = null) {
    return shorten(view, mm).map(s => s.box.slice());
  }

  function compatible(saved, view, mm, locale) {
    const bounds = frame(view, mm);
    if (!Array.isArray(saved) || saved.length !== bounds.length ||
        !saved.every(box => Array.isArray(box) && box.length === 4 && box.every(Number.isFinite) &&
          box[0] < box[2] && box[1] < box[3])) throw Error(tr(locale, 'Invalid framing.', '画幅坐标无效。'));
    if (!bounds.every((b, i) => b.every((n, j) => j < 2 ? n >= saved[i][j] - 1e-6 : n <= saved[i][j] + 1e-6))) {
      throw Error(tr(locale, 'This result extends beyond the saved frame. Unlock framing first.',
        '新光路超出保存的取景范围。请先解锁机位，再保存版式。'));
    }
    if (saved.length === 2 && (saved[0][0] !== saved[1][0] || saved[0][2] !== saved[1][2] ||
        Math.abs(saved[0][3] - saved[0][1] - saved[1][3] + saved[1][1]) > 1e-6)) {
      throw Error(tr(locale, 'Keep the two sections at the same scale.', '双截面需要相同的物理比例。'));
    }
    return saved;
  }

  // Resolve a view again on every import, even if its ordinal or member order has changed.
  function restore(cuts, file, locale = 'en') {
    function check(ok) {
      if (!ok) throw Error(tr(locale, 'Select a valid figure layout JSON file.', '请选择有效的制图版式 JSON 文件。'));
    }
    check(record(file) && file.schema === schema && [1, 2].includes(file.version));
    const view = choose(cuts, file.plane, locale);
    check(file.plane === view.pl.name);
    check([90, 180].includes(file.width_mm) && [300, 600].includes(file.png_dpi));
    check(Number.isInteger(file.stroke_percent) && file.stroke_percent >= 60 && file.stroke_percent <= 180);
    check(toggles.every(k => typeof file[k] === 'boolean') && Array.isArray(file.labels));
    const res = defaults(view);
    // An earlier layout of a cut now seen from the other side keeps its names and its frame. Its label
    // positions belong to the mirrored drawing, so those labels are placed again.
    const mirrored = (view.sides || [view]).map(s => s.pl.up < 0 && !file.vertical);
    if (file.version === 2) {
      check(['paper', 'article', 'video'].includes(file.preset));
      res.preset = file.preset;
      if (file.label_mode !== undefined) {
        check(['auto', 'ids', 'numbers', 'off'].includes(file.label_mode));
        res.label_mode = file.label_mode;
      }
      if (file.magnification != null) {
        check([2, 4, 8, 16, 32, 64, 128].includes(file.magnification));
        res.magnification = file.magnification;
      }
      if (file.arrows != null) {
        check(typeof file.arrows === 'boolean');
        res.arrows = file.arrows;
      }
      if (file.font_percent != null) {
        check(Number.isInteger(file.font_percent) && file.font_percent >= 80 && file.font_percent <= 135);
        res.font_percent = file.font_percent;
      }
      if (file.fields != null) {
        check(['all','three','five'].includes(file.fields));
        res.fields = file.fields;
      }
      if (file.input_mm != null) {
        check(Number.isFinite(file.input_mm) && file.input_mm > 0);
        res.input_mm = file.input_mm;
      }
      if (file.frame_mm != null) {
        if (view.pl.basis && (!file.basis || !Number.isFinite(file.offset_mm) ||
            Math.abs(file.offset_mm-view.pl.offset) > 1e-4 ||
            !['u','v','n'].every(k => Array.isArray(file.basis[k]) && file.basis[k].length === 3 &&
              file.basis[k].every((x,i) => Number.isFinite(x) && Math.abs(x-view.pl.basis[k][i]) < 1e-5)))) {
          throw Error(tr(locale, 'The section axes changed. Unlock the frame first.', '截面的坐标轴有变化，请先取消锁定机位。'));
        }
        res.frame_mm = compatible(!Array.isArray(file.frame_mm) ? file.frame_mm : file.frame_mm.map((box, i) =>
          mirrored[i] && Array.isArray(box) ? [box[0], -box[3], box[2], -box[1]] : box), view, res.input_mm, locale);
      }
      if (file.detail != null) {
        check(!view.sides && typeof file.detail === 'string' &&
          (file.detail === 'waist' || view.optics.some(o => detailId(o) === file.detail)));
        res.detail = file.detail;
      }
    }
    if (file.wavelength_nm !== 'all' && !view.wave.includes(file.wavelength_nm)) {
      throw Error(tr(locale, 'That wavelength is absent from this section.', '该截面没有所选波长的追迹数据。'));
    }
    for (const k of [...toggles, 'wavelength_nm', 'width_mm', 'png_dpi', 'stroke_percent']) res[k] = file[k];
    const edits = new Map();
    for (const item of file.labels) {
      check(record(item) && typeof item.element === 'string' && typeof item.member === 'string');
      const {at, name, section} = item;
      check(view.sides ? view.sides.some(s => s.pl.name === section) : section === undefined);
      check(!edits.has(key(item)) && (name === null || validLabel(name)));
      check(at === null || (Array.isArray(at) && at.length === 2 && at.every(v => Number.isFinite(v) && v >= 0 && v <= 1)));
      const side = view.sides ? view.sides.findIndex(s => s.pl.name === section) : 0;
      edits.set(key(item), {name, at: mirrored[side] ? null : at});
    }
    let matched = 0;
    for (const label of res.labels) {
      const edit = edits.get(key(label));
      if (edit) { Object.assign(label, edit); matched++; }
    }
    if (!matched && (file.labels.length || res.labels.length)) {
      throw Error(tr(locale, 'No matching elements in this section.', '当前截面没有与该版式匹配的元件。'));
    }
    if (!res.pupils && res.detail === 'waist') {
      throw Error(tr(locale, 'Show pupil samples to enlarge a crossing.', '放大交点时需要显示光束采样。'));
    }
    return {view, layout: res, matched};
  }

  function detailId(o) { return JSON.stringify(o.key); }

  function setup(cuts, file, overrides = {}, locale = 'en') {
    const start = file ? restore(cuts, file, locale) : {view: choose(cuts, overrides.plane, locale)};
    const view = start.view;
    const layout = start.layout || defaults(view);
    // A batch may include the layout's own preset. Reuse its exact paper
    // dimensions, ink and line weight before applying explicit overrides.
    if (overrides.preset && overrides.preset !== layout.preset) Object.assign(layout, preset(overrides.preset));
    for (const k of [...toggles, 'wavelength_nm', 'width_mm', 'png_dpi', 'stroke_percent', 'magnification', 'label_mode', 'fields', 'arrows', 'input_mm', 'font_percent']) {
      if (overrides[k] != null) layout[k] = overrides[k];
    }
    if (overrides.detail != null) {
      const target = overrides.detail;
      if (target === 'waist') layout.detail = target;
      else {
        let found = view.optics.filter(o => o.key[1] === target || detailId(o) === target);
        if (!found.length) found = view.optics.filter(o => o.key[0] === target);
        if (found.length !== 1) throw Error(tr(locale, 'Select one optical element for the detail.', '请指定一个元件做局部放大。'));
        layout.detail = detailId(found[0]);
      }
    }
    if (overrides.lock_frame) layout.frame_mm = frame(view, layout.input_mm);
    const resolved = restore(cuts, layout, locale);
    if (file) resolved.matched = start.matched;
    return resolved;
  }

  scope.OSOFigureState = {views, choose, preset, usage, defaults, setup, restore, frame, shorten, detailId, validLabel};
})(window);
